from . import render, store
from .recall import HOOK, Recall, recall

RULES_HEADING = "Standing instructions:\n"


async def session_start(conn, owner: str, project: str) -> dict:
    rows = await store.instructions(conn, owner, project)
    sections = [RULES_HEADING + render.instructions(rows) if rows else ""]
    shown: list[str] = []
    entity_id = await store.find_entity(conn, owner, project) if project else None
    if entity_id is not None:
        entity = await store.get_entities(conn, owner, [entity_id])
        note_titles = await store.ranked_notes(conn, owner, [entity_id], None)
        facts = [
            fact for fact in await store.ranked_facts(conn, owner, [entity_id], None)
            if fact["basis"] == "stated"
        ]
        about = Recall(entity, facts[: HOOK.facts], note_titles[: HOOK.notes])
        sections.append(render.facts_and_notes(about))
        shown = render.shown_ids(about)
    return {
        "context": render.context(project, sections),
        "shown": shown,
        "digest": render.digest(rows),
    }


async def prompt(
    conn, owner: str, project: str, query: str, *, embed, recent: str = "",
    exclude: frozenset[str] = frozenset(), digest: str | None = None,
) -> dict:
    rows = await store.instructions(conn, owner, project)
    current = render.digest(rows)
    changed = digest is not None and digest != current
    result = await recall(
        conn, owner, query, embed=embed, project=project, recent=recent, limits=HOOK, exclude=exclude
    )
    sections = [
        RULES_HEADING + render.instructions(rows) if changed and rows else "",
        render.facts_and_notes(result),
    ]
    return {
        "context": render.context(project, sections),
        "shown": render.shown_ids(result),
        "digest": current,
    }
