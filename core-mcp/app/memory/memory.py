import logging
import os
import re
from datetime import datetime, timezone

from ..infra import pg
from . import embeddings, kg
from .embeddings import embed
from .search import above_floor, rrf_fuse, scope_filter
from .taxonomy import normalize_category, normalize_recall, recall_tier

logger = logging.getLogger("continuum.memory")

HALF_LIFE_DAYS = float(os.environ.get("CONTINUUM_MEMORY_RECENCY_HALFLIFE_DAYS", "365"))
RECENCY_FLOOR = float(os.environ.get("CONTINUUM_MEMORY_RECENCY_FLOOR", "0.7"))

_TAG_SUFFIX = re.compile(r"(\s*\[[^\[\]]*\])+\s*$")


def clean_name(name: str) -> str:
    return _TAG_SUFFIX.sub("", name).strip() or name.strip()


def _iso(value):
    return value.isoformat() if hasattr(value, "isoformat") else value


async def save(
    name: str,
    category: str,
    description: str,
    content: str,
    owner: str = "",
    project: str = "",
    supersedes: list[str] | None = None,
    recall: str | None = None,
) -> dict:
    name = clean_name(name)
    category = normalize_category(category)
    tier = normalize_recall(recall, category)
    now = datetime.now(timezone.utc)
    if not supersedes:
        current = await get_entry(name, owner=owner)
        if current and current["archived_at"] is None and (
            current["category"], current["recall"], current["description"], current["content"], current["project"]
        ) == (category, tier, description, content, project):
            # Identical re-save (imports, a model re-sending what it read,
            # session capture restating an entry): nothing to re-embed and no
            # reason to pay for another LLM graph extraction.
            return {
                "name": name,
                "category": category,
                "project": project,
                "recall": tier,
                "description": description,
                "updated_at": current["updated_at"].isoformat(),
                "unchanged": True,
            }
    embedding = await embed(f"{description}\n\n{content}")
    async with pg.pool().acquire() as conn:
        async with conn.transaction():
            await conn.execute(
                """
                INSERT INTO memory (owner, name, category, recall, description, content, embedding, created_at, updated_at, project)
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)
                ON CONFLICT (owner, name) DO UPDATE SET
                    category    = EXCLUDED.category,
                    project     = EXCLUDED.project,
                    recall      = EXCLUDED.recall,
                    description = EXCLUDED.description,
                    content     = EXCLUDED.content,
                    embedding   = EXCLUDED.embedding,
                    updated_at  = EXCLUDED.updated_at,
                    archived_at = NULL
                """,
                owner, name, category, tier, description, content, embedding, now, now, project,
            )
            if supersedes:
                await conn.execute(
                    "UPDATE memory SET archived_at = $1 WHERE owner = $2 AND name = ANY($3::text[])",
                    now, owner, supersedes,
                )
    if tier != "always":
        kg.schedule_extract(owner, name, f"{description}\n\n{content}", now.isoformat())
    return {
        "name": name,
        "category": category,
        "project": project,
        "recall": tier,
        "description": description,
        "updated_at": now.isoformat(),
    }


async def get_entry(name: str, owner: str = "") -> dict | None:
    async with pg.pool().acquire() as conn:
        row = await conn.fetchrow(
            "SELECT name, category, project, recall, description, content, updated_at, archived_at "
            "FROM memory WHERE owner = $1 AND name = $2",
            owner, name,
        )
    return dict(row) if row else None


async def append(name: str, text: str, owner: str = "") -> dict | None:
    """Add a line to an existing entry without resending its whole body.

    Routes through `save` so the entry is re-embedded and re-extracted exactly as
    a full write would be. Exists because rewriting `content` wholesale to add one
    fact is the main way memories silently lose material — a model that has to
    reproduce 2KB of text to append a sentence will eventually truncate it."""
    entry = await get_entry(name, owner=owner)
    if entry is None:
        return None
    addition = (text or "").strip()
    if not addition:
        return entry
    content = f"{entry['content'].rstrip()}\n{addition}"
    return await save(
        name,
        entry["category"],
        entry["description"],
        content,
        owner=owner,
        project=entry["project"],
        recall=entry["recall"],
    )


async def set_recall(name: str, recall: str, owner: str = "") -> str | None:
    """Move an existing entry between recall tiers without re-saving it through a
    model. Returns the tier actually applied, or None if there was no such entry.
    Rejects an unrecognized tier rather than falling back to a default — silently
    demoting a standing rule to relevance-gated is exactly the failure this whole
    split exists to prevent."""
    tier = recall_tier(recall)
    if tier is None:
        raise ValueError(f"Unknown recall tier '{recall}' (expected always, relevance, or manual)")
    async with pg.pool().acquire() as conn:
        result = await conn.execute(
            "UPDATE memory SET recall = $1 WHERE owner = $2 AND name = $3",
            tier, owner, name,
        )
    return None if result == "UPDATE 0" else tier


async def move(name: str, project: str, owner: str = "") -> bool:
    async with pg.pool().acquire() as conn:
        result = await conn.execute(
            "UPDATE memory SET project = $1 WHERE owner = $2 AND name = $3",
            project, owner, name,
        )
    return result != "UPDATE 0"


async def set_category(name: str, category: str, owner: str = "") -> bool:
    async with pg.pool().acquire() as conn:
        result = await conn.execute(
            "UPDATE memory SET category = $1 WHERE owner = $2 AND name = $3",
            normalize_category(category), owner, name,
        )
    return result != "UPDATE 0"


async def search(
    query: str,
    top_k: int = 5,
    category: str | None = None,
    owner: str = "",
    recall_in: list[str] | None = None,
    *,
    projects: list[str] | None = None,
    exclude_projects: list[str] | None = None,
    query_embedding: list[float] | None = None,
    min_similarity: float | None = None,
    lexical: bool = True,
) -> list[dict]:
    """Hybrid (semantic + lexical) memory search. `recall_in` restricts the result
    to given recall tiers — the auto-injection path passes ["relevance"] so
    always-on directives aren't ranked twice and `manual` entries stay opted out;
    explicit searches leave it unset and see every tier.

    `query_embedding` skips re-embedding when the caller already has one;
    `min_similarity` drops semantic hits below that cosine (lexical hits are
    exact-term matches and stay)."""
    if query_embedding is None:
        query_embedding = await embed(query)
    pool_size = top_k * 4

    filters = ["owner = $1", "archived_at IS NULL"]
    params: list = [owner]
    if category:
        params.append(normalize_category(category))
        filters.append(f"category = ${len(params)}")
    if recall_in:
        params.append(list(recall_in))
        filters.append(f"recall = ANY(${len(params)}::text[])")
    where = " AND ".join(filters) + scope_filter(params, projects, exclude_projects)
    n = len(params)

    async with pg.pool().acquire() as conn:
        semantic = await conn.fetch(
            f"""
            SELECT name, category, project, recall, description, content, updated_at,
                   1 - (embedding <=> ${n + 1}) AS similarity
            FROM memory
            WHERE {where}
            ORDER BY embedding <=> ${n + 1}
            LIMIT ${n + 2}
            """,
            *params, query_embedding, pool_size,
        )
        lexical_rows = [] if not lexical else await conn.fetch(
            f"""
            SELECT name, category, project, recall, description, content, updated_at
            FROM memory
            WHERE {where}
              AND content_tsv @@ plainto_tsquery('english', ${n + 1})
            ORDER BY ts_rank(content_tsv, plainto_tsquery('english', ${n + 1})) DESC
            LIMIT ${n + 2}
            """,
            *params, query, pool_size,
        )

    scores, rows = rrf_fuse((above_floor(semantic, min_similarity), lexical_rows), key="name")

    now = datetime.now(timezone.utc)
    scored = []
    for name, rrf_score in scores.items():
        row = rows[name]
        updated_at = row["updated_at"]
        age_days = max((now - updated_at).total_seconds() / 86400, 0.0)
        recency_factor = 0.5 ** (age_days / HALF_LIFE_DAYS)
        final_score = rrf_score * (RECENCY_FLOOR + (1 - RECENCY_FLOOR) * recency_factor)
        scored.append((final_score, row))
    scored.sort(key=lambda pair: pair[0], reverse=True)
    scored = scored[:top_k]

    results = []
    for final_score, row in scored:
        updated_at = row["updated_at"]
        results.append({
            "name": row["name"],
            "category": row["category"],
            "project": row["project"],
            "recall": row["recall"],
            "description": row["description"],
            "content": row["content"],
            "score": final_score,
            "updated_at": updated_at.isoformat() if hasattr(updated_at, "isoformat") else updated_at,
        })
    return results


async def list_directives(owner: str = "", projects: list[str] | None = None) -> list[dict]:
    """Always-on entries, newest first — the tier the auto-context hook injects
    verbatim on every message regardless of topic."""
    params: list = [owner]
    scope = scope_filter(params, projects)
    async with pg.pool().acquire() as conn:
        rows = await conn.fetch(
            "SELECT name, category, project, description, content, updated_at FROM memory "
            f"WHERE owner = $1 AND recall = 'always' AND archived_at IS NULL{scope} "
            "ORDER BY updated_at DESC",
            *params,
        )
    return [
        {
            "name": row["name"],
            "category": row["category"],
            "project": row["project"],
            "description": row["description"],
            "content": row["content"],
        }
        for row in rows
    ]


async def list_entries(
    category: str | None = None,
    owner: str = "",
    include_archived: bool = False,
    projects: list[str] | None = None,
) -> list[dict]:
    params: list = [owner]
    where = "owner = $1" + ("" if include_archived else " AND archived_at IS NULL")
    if category:
        params.append(normalize_category(category))
        where += f" AND category = ${len(params)}"
    where += scope_filter(params, projects)
    async with pg.pool().acquire() as conn:
        rows = await conn.fetch(
            "SELECT name, category, project, recall, description, updated_at, archived_at FROM memory "
            f"WHERE {where} ORDER BY updated_at DESC",
            *params,
        )
    return [
        {
            "name": row["name"],
            "category": row["category"],
            "project": row["project"],
            "recall": row["recall"],
            "description": row["description"],
            "updated_at": _iso(row["updated_at"]),
            "archived_at": _iso(row["archived_at"]) if row["archived_at"] else None,
        }
        for row in rows
    ]


async def archive(name: str, owner: str = "") -> bool:
    async with pg.pool().acquire() as conn:
        result = await conn.execute(
            "UPDATE memory SET archived_at = $1 WHERE owner = $2 AND name = $3 AND archived_at IS NULL",
            datetime.now(timezone.utc), owner, name,
        )
    return result != "UPDATE 0"


async def restore(name: str, owner: str = "") -> bool:
    async with pg.pool().acquire() as conn:
        result = await conn.execute(
            "UPDATE memory SET archived_at = NULL WHERE owner = $1 AND name = $2 AND archived_at IS NOT NULL",
            owner, name,
        )
    return result != "UPDATE 0"


async def list_full(owner: str = "", projects: list[str] | None = None) -> list[dict]:
    params: list = [owner]
    scope = scope_filter(params, projects)
    async with pg.pool().acquire() as conn:
        rows = await conn.fetch(
            "SELECT name, category, project, recall, description, content, created_at, updated_at, archived_at "
            f"FROM memory WHERE owner = $1{scope} ORDER BY updated_at DESC",
            *params,
        )
    return [
        {
            "name": row["name"],
            "category": row["category"],
            "project": row["project"],
            "recall": row["recall"],
            "description": row["description"],
            "content": row["content"],
            "created_at": _iso(row["created_at"]),
            "updated_at": _iso(row["updated_at"]),
            "archived_at": _iso(row["archived_at"]) if row["archived_at"] else None,
        }
        for row in rows
    ]


async def list_by_names(names: list[str], owner: str = "", projects: list[str] | None = None) -> list[dict]:
    params: list = [owner, names]
    scope = scope_filter(params, projects)
    async with pg.pool().acquire() as conn:
        rows = await conn.fetch(
            "SELECT name, category, project, recall, description, content, updated_at FROM memory "
            f"WHERE owner = $1 AND name = ANY($2::text[]) AND archived_at IS NULL{scope} ORDER BY updated_at DESC",
            *params,
        )
    return [
        {
            "name": row["name"],
            "category": row["category"],
            "project": row["project"],
            "recall": row["recall"],
            "description": row["description"],
            "content": row["content"],
            "updated_at": _iso(row["updated_at"]),
        }
        for row in rows
    ]


async def delete(name: str, owner: str = "") -> bool:
    async with pg.pool().acquire() as conn:
        result = await conn.execute(
            "DELETE FROM memory WHERE owner = $1 AND name = $2",
            owner, name,
        )
    return result != "DELETE 0"


async def delete_account(clerk_id: str) -> int:
    async with pg.pool().acquire() as conn:
        async with conn.transaction():
            result = await conn.execute("DELETE FROM memory WHERE owner = $1", clerk_id)
            await conn.execute("DELETE FROM project WHERE owner = $1", clerk_id)
    return int(result.split()[-1])


async def get_hook_context_enabled(clerk_id: str) -> bool:
    async with pg.pool().acquire() as conn:
        value = await conn.fetchval(
            "SELECT hook_context_enabled FROM account_settings WHERE clerk_id = $1",
            clerk_id,
        )
    return True if value is None else value


async def set_hook_context_enabled(clerk_id: str, enabled: bool) -> None:
    async with pg.pool().acquire() as conn:
        await conn.execute(
            """
            INSERT INTO account_settings (clerk_id, hook_context_enabled, updated_at)
            VALUES ($1, $2, now())
            ON CONFLICT (clerk_id) DO UPDATE
                SET hook_context_enabled = $2, updated_at = now()
            """,
            clerk_id, enabled,
        )


async def get_memory_stats(clerk_id: str) -> dict:
    async with pg.pool().acquire() as conn:
        total = await conn.fetchval("SELECT COUNT(*) FROM memory WHERE owner = $1", clerk_id)
        by_category = await conn.fetch(
            "SELECT category, COUNT(*) AS count FROM memory WHERE owner = $1 "
            "GROUP BY category ORDER BY count DESC",
            clerk_id,
        )
        by_recall = await conn.fetch(
            "SELECT recall, COUNT(*) AS count FROM memory WHERE owner = $1 AND archived_at IS NULL "
            "GROUP BY recall ORDER BY count DESC",
            clerk_id,
        )
        by_project = await conn.fetch(
            "SELECT project, COUNT(*) AS count FROM memory WHERE owner = $1 "
            "GROUP BY project ORDER BY count DESC",
            clerk_id,
        )
        created_per_day = await conn.fetch(
            "SELECT date_trunc('day', created_at) AS day, COUNT(*) AS count FROM memory "
            "WHERE owner = $1 GROUP BY day ORDER BY day",
            clerk_id,
        )
    return {
        "total_entries": total,
        "by_category": [{"category": r["category"], "count": r["count"]} for r in by_category],
        "by_recall": [{"recall": r["recall"], "count": r["count"]} for r in by_recall],
        "by_project": [{"project": r["project"], "count": r["count"]} for r in by_project],
        "created_per_day": [
            {"day": r["day"].date().isoformat(), "count": r["count"]}
            for r in created_per_day
        ],
    }


async def start() -> None:
    logger.info("Memory store ready (embeddings=fastembed:%s)", embeddings.EMBEDDING_MODEL)


async def stop() -> None:
    logger.info("Memory store stopped")


async def nearest(
    owner: str, query_embedding: list[float], projects: list[str] | None = None
) -> tuple[str, float] | None:
    """The single closest active entry by cosine, any recall tier — used to
    catch a new entry that restates an existing one under a different name."""
    params: list = [owner, query_embedding]
    scope = scope_filter(params, projects)
    async with pg.pool().acquire() as conn:
        row = await conn.fetchrow(
            f"""
            SELECT name, 1 - (embedding <=> $2) AS similarity FROM memory
            WHERE owner = $1 AND archived_at IS NULL{scope}
            ORDER BY embedding <=> $2 LIMIT 1
            """,
            *params,
        )
    return (row["name"], float(row["similarity"])) if row else None
