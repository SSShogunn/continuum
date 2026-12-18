from typing import NamedTuple

from . import store

FUZZY_THRESHOLD = 0.6
CARD_CUTOFF = 0.75


class Limits(NamedTuple):
    facts: int
    notes: int
    stated_only: bool


HOOK = Limits(facts=8, notes=3, stated_only=True)
TOOL = Limits(facts=20, notes=5, stated_only=False)


class Recall(NamedTuple):
    seeds: list[dict]
    facts: list[dict]
    notes: list[dict]


NOTHING = Recall([], [], [])


async def _named(conn, owner: str, text: str) -> list[int]:
    exact = [row["id"] for row in await store.names_within(conn, owner, text)]
    return list(dict.fromkeys(exact)) or await store.similar_names(conn, owner, text, FUZZY_THRESHOLD)


async def recall(
    conn,
    owner: str,
    query: str,
    *,
    embed,
    project: str = "",
    recent: str = "",
    limits: Limits = TOOL,
    exclude: frozenset[str] = frozenset(),
    all_projects: bool = False,
) -> Recall:
    query = query.strip()
    if not query:
        return NOTHING

    def visible(entity_project: str) -> bool:
        return all_projects or entity_project in ("", project)

    async def seeds_among(ids: list[int]) -> list[dict]:
        if not ids:
            return []
        return [row for row in await store.get_entities(conn, owner, ids) if visible(row["project"])]

    vector = None
    seeds = await seeds_among(await _named(conn, owner, query))
    if not seeds and recent:
        seeds = await seeds_among(await _named(conn, owner, recent))
    if not seeds:
        vector = await embed(query)
        seeds = await seeds_among(await store.nearest_entities(conn, owner, vector, CARD_CUTOFF))
    if not seeds:
        return NOTHING
    if vector is None:
        vector = await embed(query)

    seed_ids = {row["id"] for row in seeds}
    anchor = await store.find_entity(conn, owner, project) if project else None
    wanted = list(seed_ids | ({anchor} if anchor else set()))

    facts = [
        fact for fact in await store.ranked_facts(conn, owner, wanted, vector)
        if visible(fact["project"])
        and f"f{fact['id']}" not in exclude
        and (fact["basis"] == "stated" or not limits.stated_only)
    ]

    def rank(fact: dict) -> tuple[int, float]:
        touched = (fact["entity_id"] in seed_ids) + (fact["value_entity_id"] in seed_ids)
        return 2 - touched, -fact["similarity"]

    notes = [
        note for note in await store.ranked_notes(conn, owner, list(seed_ids), vector)
        if f"n{note['id']}" not in exclude
    ]
    return Recall(seeds, sorted(facts, key=rank)[: limits.facts], notes[: limits.notes])
