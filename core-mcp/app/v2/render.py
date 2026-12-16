import hashlib

from .recall import Recall

HEADER = "Continuum memory"


def shown_ids(result: Recall) -> list[str]:
    return [f"f{fact['id']}" for fact in result.facts] + [f"n{note['id']}" for note in result.notes]


def facts_and_notes(result: Recall, *, with_ids: bool = False, with_bodies: bool = False) -> str:
    seeds = {entity["id"] for entity in result.seeds}
    groups: dict[str, list[str]] = {}
    for fact in result.facts:
        tag = f" [f{fact['id']}]" if with_ids else ""
        incoming = fact["entity_id"] not in seeds and fact["value_entity_id"] in seeds
        if incoming:
            heading, line = fact["value"], f"{fact['entity']} {fact['attribute']} {fact['value']}{tag}"
        else:
            heading, line = fact["entity"], f"{fact['attribute']} = {fact['value']}{tag}"
        groups.setdefault(heading, []).append(line)

    kinds = {entity["name"]: entity["kind"] for entity in result.seeds}
    lines = [
        f"{name}{f' ({kinds[name]})' if name in kinds else ''}: {' · '.join(items)}"
        for name, items in groups.items()
    ]
    for note in result.notes:
        tag = f" [n{note['id']}]" if with_ids else ""
        lines.append(f"note: {note['entity']} › {note['title']}{tag}")
        if with_bodies:
            lines.append(note["body"])
    return "\n".join(lines)


def instructions(rows: list[dict]) -> str:
    return "\n".join(f"- {row['text']}" for row in rows)


def digest(rows: list[dict]) -> str:
    joined = "\x1f".join(f"{row['slug']}\x1e{row['project']}\x1e{row['text']}" for row in rows)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()[:16]


def context(project: str, sections: list[str]) -> str | None:
    body = [section for section in sections if section]
    if not body:
        return None
    return "\n\n".join([f"{HEADER} (project: {project or 'global'})", *body])
