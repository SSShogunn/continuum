import hashlib
import json
import re
from datetime import datetime

from .registry import SEED, Attribute, normalize_attribute, normalize_name, normalize_value


async def _lock(conn, *parts) -> None:
    await conn.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))", "\x1f".join(map(str, parts))
    )


async def seed_attributes(conn, owner: str) -> None:
    await conn.executemany(
        "INSERT INTO attribute (owner, name, cardinality, value_type) VALUES ($1, $2, $3, $4) "
        "ON CONFLICT (owner, name) DO NOTHING",
        [(owner, *attribute) for attribute in SEED],
    )


async def ensure_attribute(conn, owner: str, name: str, value_type: str = "text") -> Attribute:
    key = normalize_attribute(name)
    key = await conn.fetchval(
        "SELECT attribute FROM attribute_alias WHERE owner = $1 AND alias = $2", owner, key
    ) or key
    await conn.execute(
        "INSERT INTO attribute (owner, name, cardinality, value_type) VALUES ($1, $2, 'many', $3) "
        "ON CONFLICT (owner, name) DO NOTHING",
        owner, key, value_type,
    )
    row = await conn.fetchrow(
        "SELECT name, cardinality, value_type FROM attribute WHERE owner = $1 AND name = $2", owner, key
    )
    return Attribute(**row)


async def find_entity(conn, owner: str, name: str) -> int | None:
    norm = normalize_name(name)
    return await conn.fetchval(
        "SELECT id FROM entity WHERE owner = $1 AND name_norm = $2 "
        "UNION ALL SELECT entity_id FROM entity_alias WHERE owner = $1 AND alias_norm = $2 LIMIT 1",
        owner, norm,
    )


async def ensure_entity(
    conn, owner: str, name: str, kind: str, project: str = "", summary: str = "", card_embedding=None
) -> int:
    existing = await find_entity(conn, owner, name)
    if existing is not None:
        return existing
    return await conn.fetchval(
        "INSERT INTO entity (owner, name, name_norm, kind, project, summary, card_embedding) "
        "VALUES ($1, $2, $3, $4, $5, $6, $7) "
        "ON CONFLICT (owner, name_norm) DO UPDATE SET updated_at = now() RETURNING id",
        owner, " ".join(name.split()), normalize_name(name), kind, project, summary, card_embedding,
    )


async def add_alias(conn, owner: str, alias: str, entity_id: int) -> None:
    await conn.execute(
        "INSERT INTO entity_alias (owner, alias_norm, entity_id) VALUES ($1, $2, $3) "
        "ON CONFLICT (owner, alias_norm) DO NOTHING",
        owner, normalize_name(alias), entity_id,
    )


async def add_source(conn, owner: str, kind: str, text: str, project: str = "") -> tuple[int, bool]:
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    created = await conn.fetchval(
        "INSERT INTO source (owner, project, kind, text, text_hash) VALUES ($1, $2, $3, $4, $5) "
        "ON CONFLICT (owner, text_hash) DO NOTHING RETURNING id",
        owner, project, kind, text, digest,
    )
    if created is not None:
        return created, True
    existing = await conn.fetchval(
        "SELECT id FROM source WHERE owner = $1 AND text_hash = $2", owner, digest
    )
    return existing, False


async def put_fact(
    conn,
    owner: str,
    entity_id: int,
    attribute: Attribute,
    *,
    statement: str,
    quote: str,
    valid_from: datetime,
    value_text: str | None = None,
    value_entity_id: int | None = None,
    basis: str = "stated",
    source_id: int | None = None,
    embedding=None,
) -> str:
    value_key = f"#{value_entity_id}" if value_entity_id is not None else normalize_value(value_text)
    slot = "" if attribute.cardinality == "one" else value_key

    async with conn.transaction():
        await _lock(conn, owner, entity_id, attribute.name, slot)
        rows = await conn.fetch(
            "SELECT id, value_text, value_entity_id, basis, valid_from, valid_to FROM fact "
            "WHERE owner = $1 AND entity_id = $2 AND attribute = $3 AND slot = $4 ORDER BY valid_from",
            owner, entity_id, attribute.name, slot,
        )

        def same_value(row) -> bool:
            if value_entity_id is not None:
                return row["value_entity_id"] == value_entity_id
            return row["value_text"] is not None and normalize_value(row["value_text"]) == value_key

        current = next((row for row in rows if row["valid_to"] is None), None)

        if current is not None and same_value(current):
            await conn.execute(
                "UPDATE fact SET last_confirmed_at = now(), valid_from = LEAST(valid_from, $2), "
                "basis = CASE WHEN $3 = 'stated' THEN 'stated' ELSE basis END WHERE id = $1",
                current["id"], valid_from, basis,
            )
            return "confirmed"

        if any(
            same_value(row) and row["valid_to"] is not None and row["valid_from"] <= valid_from <= row["valid_to"]
            for row in rows
        ):
            return "ignored"

        if current is not None and current["basis"] == "stated" and basis == "inferred":
            return "ignored"

        later = next((row["valid_from"] for row in rows if row["valid_from"] > valid_from), None)
        outcome = "history" if later is not None else "inserted"

        if later is not None:
            await conn.execute(
                "UPDATE fact SET valid_to = $5 WHERE owner = $1 AND entity_id = $2 AND attribute = $3 "
                "AND slot = $4 AND valid_from < $5 AND valid_to > $5",
                owner, entity_id, attribute.name, slot, valid_from,
            )
        elif current is not None:
            await conn.execute("UPDATE fact SET valid_to = $2 WHERE id = $1", current["id"], valid_from)
            outcome = "superseded"

        await conn.execute(
            "INSERT INTO fact (owner, entity_id, attribute, slot, value_text, value_entity_id, statement, "
            "quote, basis, source_id, embedding, valid_from, valid_to) "
            "VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13)",
            owner, entity_id, attribute.name, slot, value_text, value_entity_id, statement, quote, basis,
            source_id, embedding, valid_from, later,
        )
        return outcome


async def close_fact(conn, owner: str, fact_id: int, at: datetime) -> bool:
    result = await conn.execute(
        "UPDATE fact SET valid_to = $3 WHERE owner = $1 AND id = $2 AND valid_to IS NULL", owner, fact_id, at
    )
    return result != "UPDATE 0"


_FACTS = (
    "SELECT f.id, f.entity_id, e.name AS entity, f.attribute, "
    "coalesce(v.name, f.value_text) AS value, f.value_entity_id, f.statement, f.basis, "
    "f.valid_from, f.valid_to FROM fact f "
    "JOIN entity e ON e.id = f.entity_id "
    "LEFT JOIN entity v ON v.id = f.value_entity_id "
    "WHERE f.owner = $1 "
)


async def current_facts(conn, owner: str, entity_ids: list[int]) -> list[dict]:
    rows = await conn.fetch(
        _FACTS + "AND f.valid_to IS NULL AND (f.entity_id = ANY($2::bigint[]) "
        "OR f.value_entity_id = ANY($2::bigint[])) ORDER BY e.name, f.attribute, value",
        owner, entity_ids,
    )
    return [dict(row) for row in rows]


async def history(conn, owner: str, entity_id: int) -> list[dict]:
    rows = await conn.fetch(
        _FACTS + "AND f.entity_id = $2 ORDER BY f.attribute, f.valid_from DESC", owner, entity_id
    )
    return [dict(row) for row in rows]


async def put_note(
    conn, owner: str, entity_id: int, title: str, body: str, source_id: int | None = None, embedding=None,
    *, replace: bool = True,
) -> int | None:
    on_conflict = (
        "DO UPDATE SET body = EXCLUDED.body, source_id = EXCLUDED.source_id, "
        "embedding = EXCLUDED.embedding, updated_at = now()"
        if replace else "DO NOTHING"
    )
    return await conn.fetchval(
        "INSERT INTO note (owner, entity_id, title, title_norm, body, source_id, embedding) "
        "VALUES ($1, $2, $3, $4, $5, $6, $7) "
        f"ON CONFLICT (owner, entity_id, title_norm) {on_conflict} RETURNING id",
        owner, entity_id, title, normalize_name(title), body, source_id, embedding,
    )


async def put_instruction(
    conn, owner: str, slug: str, text: str, project: str = "", *, replace: bool = True
) -> None:
    on_conflict = (
        "DO UPDATE SET project = EXCLUDED.project, text = EXCLUDED.text, updated_at = now()"
        if replace else "DO NOTHING"
    )
    await conn.execute(
        "INSERT INTO instruction (owner, slug, project, text) VALUES ($1, $2, $3, $4) "
        f"ON CONFLICT (owner, slug) {on_conflict}",
        owner, slug, project, text,
    )


async def lock_owner(conn, owner: str) -> None:
    await _lock(conn, "write", owner)


async def list_attributes(conn, owner: str) -> tuple[dict[str, Attribute], dict[str, str]]:
    rows = await conn.fetch("SELECT name, cardinality, value_type FROM attribute WHERE owner = $1", owner)
    aliases = await conn.fetch("SELECT alias, attribute FROM attribute_alias WHERE owner = $1", owner)
    return (
        {row["name"]: Attribute(**row) for row in rows},
        {row["alias"]: row["attribute"] for row in aliases},
    )


async def names_within(conn, owner: str, text: str) -> list[dict]:
    flat = normalize_name(text)
    rows = await conn.fetch(
        "SELECT e.id, e.name, e.kind, n.norm FROM ("
        "  SELECT id AS entity_id, name_norm AS norm FROM entity WHERE owner = $1"
        "  UNION ALL SELECT entity_id, alias_norm FROM entity_alias WHERE owner = $1"
        ") n JOIN entity e ON e.id = n.entity_id WHERE strpos($2, n.norm) > 0",
        owner, flat,
    )
    return [dict(row) for row in rows if re.search(rf"(?<!\w){re.escape(row['norm'])}(?!\w)", flat)]


async def attributes_in_use(conn, owner: str, entity_ids: list[int], limit: int = 30) -> list[str]:
    rows = await conn.fetch(
        "SELECT attribute FROM fact WHERE owner = $1 AND valid_to IS NULL GROUP BY attribute "
        "ORDER BY bool_or(entity_id = ANY($2::bigint[])) DESC, count(*) DESC, attribute LIMIT $3",
        owner, entity_ids, limit,
    )
    return [row["attribute"] for row in rows]


async def cache_get(conn, key: str) -> str | None:
    return await conn.fetchval("SELECT response::text FROM extraction_cache WHERE key = $1", key)


async def cache_put(
    conn, owner: str, key: str, model: str, prompt_version: str, response: str, tokens_in: int, tokens_out: int
) -> None:
    await conn.execute(
        "INSERT INTO extraction_cache (owner, key, model, prompt_version, response, tokens_in, tokens_out) "
        "VALUES ($1, $2, $3, $4, $5::jsonb, $6, $7) ON CONFLICT (key) DO NOTHING",
        owner, key, model, prompt_version, response, tokens_in, tokens_out,
    )


async def tokens_used_today(conn) -> int:
    return await conn.fetchval(
        "SELECT coalesce(sum(tokens_in + tokens_out), 0) FROM extraction_cache "
        "WHERE created_at >= date_trunc('day', now() AT TIME ZONE 'UTC') AT TIME ZONE 'UTC'"
    )


async def get_entities(conn, owner: str, ids: list[int]) -> list[dict]:
    rows = await conn.fetch(
        "SELECT id, name, kind, project, summary FROM entity WHERE owner = $1 AND id = ANY($2::bigint[])",
        owner, ids,
    )
    return [dict(row) for row in rows]


async def similar_names(conn, owner: str, text: str, threshold: float) -> list[int]:
    rows = await conn.fetch(
        "SELECT id FROM entity WHERE owner = $1 AND length(name_norm) >= 4 "
        "AND word_similarity(name_norm, $2) >= $3 ORDER BY word_similarity(name_norm, $2) DESC, id LIMIT 5",
        owner, normalize_name(text), threshold,
    )
    return [row["id"] for row in rows]


async def nearest_entities(conn, owner: str, embedding, cutoff: float, limit: int = 3) -> list[int]:
    rows = await conn.fetch(
        "SELECT id FROM entity WHERE owner = $1 AND card_embedding IS NOT NULL "
        "AND 1 - (card_embedding <=> $2) >= $3 ORDER BY card_embedding <=> $2 LIMIT $4",
        owner, embedding, cutoff, limit,
    )
    return [row["id"] for row in rows]


async def ranked_facts(conn, owner: str, entity_ids: list[int], embedding) -> list[dict]:
    rows = await conn.fetch(
        "SELECT f.id, f.entity_id, e.name AS entity, e.kind, e.project, f.attribute, "
        "coalesce(v.name, f.value_text) AS value, f.value_entity_id, f.statement, f.basis, f.valid_from, "
        "coalesce(1 - (f.embedding <=> $3), 0) AS similarity "
        "FROM fact f JOIN entity e ON e.id = f.entity_id LEFT JOIN entity v ON v.id = f.value_entity_id "
        "WHERE f.owner = $1 AND f.valid_to IS NULL "
        "AND (f.entity_id = ANY($2::bigint[]) OR f.value_entity_id = ANY($2::bigint[])) "
        "ORDER BY similarity DESC, f.id",
        owner, entity_ids, embedding,
    )
    return [dict(row) for row in rows]


async def ranked_notes(conn, owner: str, entity_ids: list[int], embedding) -> list[dict]:
    rows = await conn.fetch(
        "SELECT n.id, n.entity_id, e.name AS entity, n.title, n.body "
        "FROM note n JOIN entity e ON e.id = n.entity_id "
        "WHERE n.owner = $1 AND n.entity_id = ANY($2::bigint[]) "
        "ORDER BY coalesce(1 - (n.embedding <=> $3), 0) DESC, n.id",
        owner, entity_ids, embedding,
    )
    return [dict(row) for row in rows]


async def instructions(conn, owner: str, project: str = "") -> list[dict]:
    rows = await conn.fetch(
        "SELECT slug, project, text FROM instruction WHERE owner = $1 AND project IN ('', $2) "
        "ORDER BY project, slug",
        owner, project,
    )
    return [dict(row) for row in rows]


async def enqueue_job(conn, owner: str, kind: str, payload: dict) -> int:
    return await conn.fetchval(
        "INSERT INTO job (owner, kind, payload) VALUES ($1, $2, $3::jsonb) RETURNING id",
        owner, kind, json.dumps(payload),
    )


async def lock_session(conn, owner: str, session_id: str) -> None:
    await _lock(conn, "capture", owner, session_id)


async def captured_turn_ids(conn, owner: str, session_id: str) -> set[str]:
    rows = await conn.fetch(
        "SELECT jsonb_array_elements_text(payload->'turn_ids') AS id FROM job "
        "WHERE owner = $1 AND payload->>'session_id' = $2",
        owner, session_id,
    )
    return {row["id"] for row in rows}


async def open_capture_job(conn, owner: str, session_id: str, project: str) -> dict | None:
    row = await conn.fetchrow(
        "SELECT id, payload::text AS payload FROM job WHERE owner = $1 AND status = 'queued' AND error IS NULL "
        "AND payload->>'source_kind' = 'capture' AND payload->>'session_id' = $2 AND payload->>'project' = $3 "
        "ORDER BY id DESC LIMIT 1 FOR UPDATE",
        owner, session_id, project,
    )
    return {"id": row["id"], "payload": json.loads(row["payload"])} if row else None


async def reschedule_job(conn, job_id: int, delay_seconds: int, payload: dict) -> None:
    await conn.execute(
        "UPDATE job SET payload = $2::jsonb, run_after = now() + make_interval(secs => $3), updated_at = now() "
        "WHERE id = $1",
        job_id, json.dumps(payload), delay_seconds,
    )


async def recent_notes(conn, owner: str, entity_ids: list[int], limit: int) -> list[dict]:
    rows = await conn.fetch(
        "SELECT n.entity_id, e.name AS entity, n.title, n.title_norm, n.body FROM note n "
        "JOIN entity e ON e.id = n.entity_id "
        "WHERE n.owner = $1 AND n.entity_id = ANY($2::bigint[]) ORDER BY n.updated_at DESC LIMIT $3",
        owner, entity_ids, limit,
    )
    return [dict(row) for row in rows]


async def claim_job(conn, stale_after_seconds: int) -> dict | None:
    row = await conn.fetchrow(
        "UPDATE job SET status = 'running', attempts = attempts + 1, updated_at = now() WHERE id = ("
        "  SELECT id FROM job WHERE (status = 'queued' AND run_after <= now()) "
        "  OR (status = 'running' AND updated_at < now() - make_interval(secs => $1)) "
        "  ORDER BY run_after, id FOR UPDATE SKIP LOCKED LIMIT 1"
        ") RETURNING id, owner, kind, payload::text AS payload, attempts",
        stale_after_seconds,
    )
    return {**row, "payload": json.loads(row["payload"])} if row else None


async def finish_job(conn, job_id: int) -> None:
    await conn.execute("UPDATE job SET status = 'done', error = NULL, updated_at = now() WHERE id = $1", job_id)


async def retry_job(conn, job_id: int, run_after, error: str, *, attempts: int, failed: bool) -> None:
    await conn.execute(
        "UPDATE job SET status = $2, run_after = $3, error = $4, attempts = $5, updated_at = now() WHERE id = $1",
        job_id, "failed" if failed else "queued", run_after, error[:500], attempts,
    )


async def record_hook_ping(conn, owner: str) -> None:
    await conn.execute(
        "INSERT INTO account_settings (clerk_id, last_hook_at) VALUES ($1, now()) "
        "ON CONFLICT (clerk_id) DO UPDATE SET last_hook_at = now()",
        owner,
    )


async def hook_context_enabled(conn, owner: str) -> bool:
    value = await conn.fetchval("SELECT hook_context_enabled FROM account_settings WHERE clerk_id = $1", owner)
    return True if value is None else value


async def set_hook_context_enabled(conn, owner: str, enabled: bool) -> None:
    await conn.execute(
        "INSERT INTO account_settings (clerk_id, hook_context_enabled, updated_at) VALUES ($1, $2, now()) "
        "ON CONFLICT (clerk_id) DO UPDATE SET hook_context_enabled = $2, updated_at = now()",
        owner, enabled,
    )


async def hook_seen(conn, owner: str, within_seconds: int) -> bool:
    return bool(await conn.fetchval(
        "SELECT 1 FROM account_settings WHERE clerk_id = $1 "
        "AND last_hook_at > now() - make_interval(secs => $2)",
        owner, within_seconds,
    ))


async def list_entities(conn, owner: str, project: str | None = None) -> list[dict]:
    rows = await conn.fetch(
        "SELECT e.id, e.name, e.kind, e.project, e.summary, "
        "(SELECT count(*) FROM fact f WHERE f.entity_id = e.id AND f.valid_to IS NULL) AS facts, "
        "(SELECT count(*) FROM note n WHERE n.entity_id = e.id) AS notes "
        "FROM entity e WHERE e.owner = $1 AND ($2::text IS NULL OR e.project IN ('', $2)) "
        "ORDER BY e.name_norm",
        owner, project,
    )
    return [dict(row) for row in rows]


async def all_instructions(conn, owner: str) -> list[dict]:
    rows = await conn.fetch(
        "SELECT slug, project, text FROM instruction WHERE owner = $1 ORDER BY project, slug", owner
    )
    return [dict(row) for row in rows]


async def delete_note(conn, owner: str, note_id: int) -> bool:
    result = await conn.execute("DELETE FROM note WHERE owner = $1 AND id = $2", owner, note_id)
    return result != "DELETE 0"


async def delete_instruction(conn, owner: str, slug: str) -> bool:
    result = await conn.execute("DELETE FROM instruction WHERE owner = $1 AND slug = $2", owner, slug)
    return result != "DELETE 0"


async def relations(conn, owner: str, project: str | None = None) -> list[dict]:
    rows = await conn.fetch(
        "SELECT f.id, f.entity_id AS source, f.value_entity_id AS target, f.attribute, f.statement "
        "FROM fact f JOIN entity e ON e.id = f.entity_id JOIN entity v ON v.id = f.value_entity_id "
        "WHERE f.owner = $1 AND f.valid_to IS NULL "
        "AND ($2::text IS NULL OR (e.project IN ('', $2) AND v.project IN ('', $2))) ORDER BY f.id",
        owner, project,
    )
    return [dict(row) for row in rows]


async def counts(conn, owner: str) -> dict:
    return dict(await conn.fetchrow(
        "SELECT (SELECT count(*) FROM entity WHERE owner = $1) AS entities, "
        "(SELECT count(*) FROM fact WHERE owner = $1 AND valid_to IS NULL) AS current_facts, "
        "(SELECT count(*) FROM fact WHERE owner = $1 AND valid_to IS NOT NULL) AS closed_facts, "
        "(SELECT count(*) FROM note WHERE owner = $1) AS notes, "
        "(SELECT count(*) FROM instruction WHERE owner = $1) AS instructions, "
        "(SELECT count(*) FROM job WHERE owner = $1 AND status IN ('queued', 'running')) AS pending_jobs, "
        "(SELECT count(*) FROM job WHERE owner = $1 AND status = 'failed') AS failed_jobs",
        owner,
    ))


async def global_entities(conn, owner: str) -> int:
    return await conn.fetchval("SELECT count(*) FROM entity WHERE owner = $1 AND project = ''", owner)


async def project_counts(conn, owner: str) -> list[dict]:
    rows = await conn.fetch(
        "SELECT p.slug AS project, p.remotes, p.paths, count(e.id) AS entities FROM project p "
        "LEFT JOIN entity e ON e.owner = p.owner AND e.project = p.slug "
        "WHERE p.owner = $1 GROUP BY p.slug, p.remotes, p.paths ORDER BY count(e.id) DESC, p.slug",
        owner,
    )
    return [{**row, "remotes": list(row["remotes"]), "paths": list(row["paths"])} for row in map(dict, rows)]


async def delete_project(conn, owner: str, project: str) -> int:
    async with conn.transaction():
        result = await conn.execute("DELETE FROM entity WHERE owner = $1 AND project = $2", owner, project)
        await conn.execute("DELETE FROM instruction WHERE owner = $1 AND project = $2", owner, project)
        await conn.execute("DELETE FROM source WHERE owner = $1 AND project = $2", owner, project)
        await conn.execute(
            "DELETE FROM job WHERE owner = $1 AND payload->>'project' = $2", owner, project
        )
        await conn.execute("DELETE FROM project WHERE owner = $1 AND slug = $2", owner, project)
    return int(result.split()[-1])


async def export(conn, owner: str) -> dict:
    queries = {
        "entities": "SELECT id, name, kind, project, summary FROM entity WHERE owner = $1 ORDER BY id",
        "aliases": "SELECT alias_norm AS alias, entity_id FROM entity_alias WHERE owner = $1 ORDER BY 1",
        "facts": "SELECT id, entity_id, attribute, value_text, value_entity_id, statement, quote, basis, "
                 "source_id, valid_from, valid_to FROM fact WHERE owner = $1 ORDER BY id",
        "notes": "SELECT id, entity_id, title, body, source_id, updated_at FROM note WHERE owner = $1 ORDER BY id",
        "instructions": "SELECT slug, project, text, updated_at FROM instruction WHERE owner = $1 ORDER BY slug",
        "sources": "SELECT id, project, kind, text, created_at FROM source WHERE owner = $1 ORDER BY id",
    }
    return {name: [dict(row) for row in await conn.fetch(query, owner)] for name, query in queries.items()}


async def lint(conn, owner: str) -> dict:
    queries = {
        "similar_attributes": "SELECT a.name AS first, b.name AS second FROM attribute a "
            "JOIN attribute b ON b.owner = a.owner AND b.name > a.name AND similarity(a.name, b.name) >= 0.7 "
            "WHERE a.owner = $1",
        "similar_entities": "SELECT a.id AS first_id, a.name AS first, b.id AS second_id, b.name AS second "
            "FROM entity a JOIN entity b ON b.owner = a.owner AND b.id > a.id "
            "AND similarity(a.name_norm, b.name_norm) >= 0.7 WHERE a.owner = $1",
        "thin_entities": "SELECT e.id, e.name FROM entity e WHERE e.owner = $1 "
            "AND NOT EXISTS (SELECT 1 FROM note n WHERE n.entity_id = e.id) "
            "AND (SELECT count(*) FROM fact f WHERE f.valid_to IS NULL "
            "AND (f.entity_id = e.id OR f.value_entity_id = e.id)) <= 1",
        "stale_facts": "SELECT f.id, e.name AS entity, f.attribute, f.value_text AS value, f.last_confirmed_at "
            "FROM fact f JOIN entity e ON e.id = f.entity_id "
            "JOIN attribute a ON a.owner = f.owner AND a.name = f.attribute "
            "WHERE f.owner = $1 AND f.valid_to IS NULL AND a.cardinality = 'one' "
            "AND f.last_confirmed_at < now() - interval '180 days'",
    }
    return {name: [dict(row) for row in await conn.fetch(query, owner)] for name, query in queries.items()}


async def delete_owner(conn, owner: str) -> None:
    async with conn.transaction():
        tables = (
            "entity_edge", "entity_node", "memory", "fact", "note", "entity", "attribute", "source",
            "instruction", "job", "extraction_cache", "project",
        )
        for table in tables:
            await conn.execute(f"DELETE FROM {table} WHERE owner = $1", owner)
