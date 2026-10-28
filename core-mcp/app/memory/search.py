import logging
import os

from ..infra import pg
from .embeddings import embed

logger = logging.getLogger("continuum.search")

RRF_K = 60
NODE_MATCH_GATE = 0.5
HOOK_RELEVANCE_GATE = float(os.environ.get("CONTINUUM_HOOK_RELEVANCE_GATE", "0.72"))


def above_floor(semantic_rows, floor: float | None) -> list:
    """Semantic candidates at or above a cosine floor. Nearest-neighbour search
    always returns *something*; without a floor the tail of an unrelated query
    rides along into auto-injected context just because it ranked."""
    if floor is None:
        return list(semantic_rows)
    return [r for r in semantic_rows if (r["similarity"] or 0.0) >= floor]


def scope_filter(params: list, projects: list[str] | None, exclude: list[str] | None = None, column: str = "project") -> str:
    clauses = []
    if projects is not None:
        params.append(list(projects))
        clauses.append(f"{column} = ANY(${len(params)}::text[])")
    if exclude:
        params.append(list(exclude))
        clauses.append(f"NOT ({column} = ANY(${len(params)}::text[]))")
    return "".join(f" AND {c}" for c in clauses)


def rrf_fuse(ranked_lists, key: str) -> tuple[dict, dict]:
    """Reciprocal-rank-fuse multiple ranked result sets keyed by `key`."""
    scores: dict = {}
    rows: dict = {}
    for ranked in ranked_lists:
        for rank, r in enumerate(ranked):
            k = r[key]
            scores[k] = scores.get(k, 0.0) + 1.0 / (RRF_K + rank + 1)
            rows[k] = r
    return scores, rows


async def graph_search(owner: str, entity: str, projects: list[str] | None = None) -> dict | None:
    norm = entity.strip().lower()
    query_embedding = await embed(entity)
    async with pg.pool().acquire() as conn:
        node = await conn.fetchrow(
            "SELECT id, name, type, summary FROM entity_node WHERE owner = $1 AND name_norm = $2 LIMIT 1",
            owner, norm,
        )
        if node is None:
            node = await conn.fetchrow(
                """
                SELECT id, name, type, summary, 1 - (name_embedding <=> $2) AS score
                FROM entity_node
                WHERE owner = $1 AND name_embedding IS NOT NULL
                ORDER BY name_embedding <=> $2
                LIMIT 1
                """,
                owner, query_embedding,
            )
            if node is None or node["score"] < NODE_MATCH_GATE:
                return None

        params: list = [owner, node["id"]]
        scope = scope_filter(params, projects, column="m.project")
        edges = await conn.fetch(
            f"""
            SELECT s.name AS source, e.predicate, t.name AS target, e.fact,
                   e.episode_name, m.project, (e.source_id = $2) AS outgoing
            FROM entity_edge e
            JOIN entity_node s ON s.id = e.source_id
            JOIN entity_node t ON t.id = e.target_id
            JOIN memory m ON m.owner = e.owner AND m.name = e.episode_name
            WHERE e.owner = $1 AND e.expired_at IS NULL AND (e.source_id = $2 OR e.target_id = $2){scope}
            ORDER BY e.created_at
            """,
            *params,
        )
    return {
        "node": {"name": node["name"], "type": node["type"], "summary": node["summary"]},
        "edges": [
            {
                "source": r["source"],
                "predicate": r["predicate"],
                "target": r["target"],
                "fact": r["fact"],
                "episode_name": r["episode_name"],
                "project": r["project"],
                "outgoing": r["outgoing"],
            }
            for r in edges
        ],
    }


async def top_similarity(
    owner: str, query_embedding: list[float], projects: list[str] | None = None
) -> tuple[float, float]:
    params: list = [query_embedding, owner]
    memory_scope = scope_filter(params, projects)
    fact_params: list = [query_embedding, owner]
    fact_scope = scope_filter(fact_params, projects, column="m.project")
    async with pg.pool().acquire() as conn:
        memory_score = await conn.fetchval(
            f"""
            SELECT 1 - (embedding <=> $1) FROM memory
            WHERE owner = $2 AND archived_at IS NULL AND recall = 'relevance'{memory_scope}
            ORDER BY embedding <=> $1 LIMIT 1
            """,
            *params,
        )
        fact_score = await conn.fetchval(
            f"""
            SELECT 1 - (e.fact_embedding <=> $1) FROM entity_edge e
            JOIN memory m ON m.owner = e.owner AND m.name = e.episode_name
            WHERE e.owner = $2 AND e.expired_at IS NULL AND m.archived_at IS NULL{fact_scope}
            ORDER BY e.fact_embedding <=> $1 LIMIT 1
            """,
            *fact_params,
        )
    return float(memory_score or 0.0), float(fact_score or 0.0)


async def fact_search(
    owner: str,
    query: str,
    top_k: int = 5,
    *,
    query_embedding: list[float] | None = None,
    min_similarity: float | None = None,
    projects: list[str] | None = None,
    exclude_projects: list[str] | None = None,
    lexical: bool = True,
) -> list[dict]:
    """Hybrid fact search. Pass `query_embedding` when the caller already has
    one (the hook path embeds once for every owner and channel). With
    `min_similarity`, semantic hits below that cosine are dropped; lexical hits
    are exact-term matches and are kept."""
    if query_embedding is None:
        query_embedding = await embed(query)
    pool_size = top_k * 3
    base = """
            FROM entity_edge e
            JOIN entity_node s ON s.id = e.source_id
            JOIN entity_node t ON t.id = e.target_id
            JOIN memory m ON m.owner = e.owner AND m.name = e.episode_name
            WHERE e.owner = $1 AND e.expired_at IS NULL AND m.archived_at IS NULL"""
    columns = "e.id, s.name AS source, e.predicate, t.name AS target, e.fact, e.episode_name, m.project"
    sem_params: list = [owner, query_embedding, pool_size]
    sem_scope = scope_filter(sem_params, projects, exclude_projects, column="m.project")
    lex_params: list = [owner, query, pool_size]
    lex_scope = scope_filter(lex_params, projects, exclude_projects, column="m.project")
    async with pg.pool().acquire() as conn:
        semantic = await conn.fetch(
            f"""
            SELECT {columns}, 1 - (e.fact_embedding <=> $2) AS similarity
            {base}{sem_scope}
            ORDER BY e.fact_embedding <=> $2
            LIMIT $3
            """,
            *sem_params,
        )
        lexical_rows = [] if not lexical else await conn.fetch(
            f"""
            SELECT {columns}
            {base}{lex_scope}
              AND e.fact_tsv @@ plainto_tsquery('english', $2)
            ORDER BY ts_rank(e.fact_tsv, plainto_tsquery('english', $2)) DESC
            LIMIT $3
            """,
            *lex_params,
        )

    scores, rows = rrf_fuse((above_floor(semantic, min_similarity), lexical_rows), key="id")
    top = sorted(scores, key=lambda i: scores[i], reverse=True)[:top_k]
    return [
        {
            "source": rows[i]["source"],
            "predicate": rows[i]["predicate"],
            "target": rows[i]["target"],
            "fact": rows[i]["fact"],
            "episode_name": rows[i]["episode_name"],
            "project": rows[i]["project"],
            "score": scores[i],
        }
        for i in top
    ]
