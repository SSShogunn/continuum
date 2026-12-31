import re
from collections import Counter
from datetime import datetime, timezone
from typing import NamedTuple

from . import embeddings
from . import resolve, store, validate
from .extract import MAX_OFFERED_FACTS, extract, find_ended, shown_notes
from .registry import normalize_name

MIN_NOTE_SOURCE = 80
_USER_TURN = re.compile(r"<user>\n(.*?)\n</user>", re.DOTALL)


class Report(NamedTuple):
    facts: Counter
    notes: int
    instructions: int
    rejected: list[str]


def _valid_from(value: str | None, reference_time: datetime) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return reference_time
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return min(parsed, reference_time)


async def ingest(
    conn,
    owner: str,
    text: str,
    *,
    kind: str = "save",
    project: str = "",
    reference_time: datetime | None = None,
    call=None,
    embed=None,
) -> Report:
    text = validate.redact(text.strip())
    reference_time = reference_time or datetime.now(timezone.utc)
    embed = embed or embeddings.embed

    await store.seed_attributes(conn, owner)
    source_id, _ = await store.add_source(conn, owner, kind, text, project)
    capture = kind == "capture"
    said = "\n".join(_USER_TURN.findall(text)) if capture else None

    shown = set()
    if capture:
        shown = {(row["entity_id"], row["title_norm"]) for row in await shown_notes(conn, owner, text, project)}

    async def attempt(rejected: tuple[str, ...] = ()):
        return await extract(
            conn, owner, text, project=project, reference_time=reference_time, call=call, rejected=rejected,
            capture=capture,
        )

    extraction = await attempt()
    attributes, attribute_aliases = await store.list_attributes(conn, owner)
    mentioned = await store.names_within(conn, owner, text)
    known = {row["norm"]: row["kind"] for row in mentioned}
    checked = validate.check(extraction, text, attributes, attribute_aliases, known, said, project)
    if any(item.endswith(validate.OWNED_BY_SOFTWARE) for item in checked.rejected):
        again = await attempt(tuple(checked.rejected))
        checked = validate.check(again, text, attributes, attribute_aliases, known, said, project)
    named = [row["id"] for row in mentioned]
    named += [await store.find_entity(conn, owner, entity.name) for entity in checked.entities.values()]
    offered = await store.current_facts(conn, owner, [entity_id for entity_id in named if entity_id])
    offered = offered[:MAX_OFFERED_FACTS]
    ended = []
    closing = said if capture else text
    if offered and closing:
        ended = validate.ended_facts(await find_ended(conn, owner, closing, offered, call=call), closing, offered)

    kept_nothing = not (checked.facts or checked.notes or checked.instructions or ended)
    fallback = not capture and kept_nothing and len(text) >= MIN_NOTE_SOURCE
    used = {normalize_name(item.fact.entity) for item in checked.facts}
    used |= {
        normalize_name(item.fact.value) for item in checked.facts if item.attribute.value_type == "entity"
    }
    used |= {normalize_name(note.entity) for note in checked.notes}
    proposals = {
        norm: entity
        for norm, entity in checked.entities.items()
        if entity.aliases or norm in used
    }
    if fallback:
        proposals = dict(list(checked.entities.items())[:1])

    cards = {
        norm: await embed(f"{e.name} ({e.kind}): {e.summary}") for norm, e in proposals.items()
    }
    statements = [await embed(item.fact.statement) for item in checked.facts]
    bodies = [await embed(f"{note.title}\n{note.body}") for note in checked.notes]

    outcomes: Counter = Counter()
    notes = 0
    async with conn.transaction():
        await store.lock_owner(conn, owner)
        ids = await resolve.entity_ids(conn, owner, proposals, project, cards)

        async def entity_id(name: str) -> int:
            return ids.get(normalize_name(name)) or await store.find_entity(conn, owner, name)

        dated = sorted(
            ((_valid_from(item.fact.valid_from, reference_time), item, vector)
             for item, vector in zip(checked.facts, statements)),
            key=lambda entry: entry[0],
        )
        for valid_from, (fact, proposed), vector in dated:
            attribute = await store.ensure_attribute(conn, owner, proposed.name, proposed.value_type)
            is_relation = attribute.value_type == "entity"
            outcomes[await store.put_fact(
                conn, owner, await entity_id(fact.entity), attribute,
                statement=fact.statement.strip(), quote=fact.quote, basis=fact.basis,
                value_text=None if is_relation else fact.value.strip(),
                value_entity_id=await entity_id(fact.value) if is_relation else None,
                valid_from=valid_from, source_id=source_id, embedding=vector,
            )] += 1

        for current in ended:
            if current["valid_from"] <= reference_time:
                outcomes["ended"] += await store.close_fact(conn, owner, current["id"], reference_time)

        for note, vector in zip(checked.notes, bodies):
            subject, title = await entity_id(note.entity), note.title.strip()
            written = await store.put_note(
                conn, owner, subject, title, note.body, source_id, vector,
                replace=not capture or (subject, normalize_name(title)) in shown,
            )
            notes += written is not None

        for instruction in checked.instructions:
            scope = project if capture or instruction.scope == "project" else ""
            await store.put_instruction(
                conn, owner, instruction.slug, instruction.text, scope, replace=not capture
            )

        if fallback:
            target = next(iter(ids.values()), None) or next((row["id"] for row in mentioned), None)
            if target is None and project:
                target = await store.ensure_entity(conn, owner, project, "project", project=project)
            if target is not None:
                title = text.splitlines()[0][:80]
                await store.put_note(conn, owner, target, title, text[: validate.MAX_NOTE], source_id)
                notes += 1

    return Report(outcomes, notes, len(checked.instructions), checked.rejected)
