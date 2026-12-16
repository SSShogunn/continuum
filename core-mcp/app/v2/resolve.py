from . import store
from .registry import Attribute, normalize_attribute, normalize_name

VALUE_TYPES = frozenset(
    {"entity", "text", "ip", "port", "url", "path", "date", "number", "bool", "version"}
)


def attribute_for(
    name: str, value_type: str, attributes: dict[str, Attribute], aliases: dict[str, str]
) -> Attribute:
    key = normalize_attribute(name)
    key = aliases.get(key, key)
    if key in attributes:
        return attributes[key]
    return Attribute(key, "many", value_type if value_type in VALUE_TYPES else "text")


async def entity_ids(conn, owner: str, proposals, project: str, cards: dict) -> dict[str, int]:
    ids: dict[str, int] = {}
    for norm, proposal in proposals.items():
        entity_id = None
        for name in (proposal.name, *proposal.aliases):
            entity_id = await store.find_entity(conn, owner, name)
            if entity_id is not None:
                break
        if entity_id is None:
            scope = project if proposal.kind in ("project", "service") else ""
            entity_id = await store.ensure_entity(
                conn, owner, proposal.name, proposal.kind, project=scope,
                summary=proposal.summary, card_embedding=cards.get(norm),
            )
        for name in (proposal.name, *proposal.aliases):
            owner_of_name = await store.find_entity(conn, owner, name)
            if owner_of_name is None:
                await store.add_alias(conn, owner, name, entity_id)
            ids[normalize_name(name)] = owner_of_name or entity_id
    return ids
