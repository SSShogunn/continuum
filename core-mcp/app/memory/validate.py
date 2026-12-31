import ipaddress
import re
from datetime import date
from typing import NamedTuple

from .extract import EndedFacts, EntityOut, Extraction, FactOut, InstructionOut, NoteOut
from .registry import MACHINE_FACTS, SOFTWARE_KINDS, TARGET_KINDS, Attribute, normalize_name
from .resolve import attribute_for

ENTITY_KINDS = frozenset(
    {"person", "organization", "project", "machine", "service", "technology", "network", "place"}
)
MAX_NAME_WORDS = 6
MAX_STATEMENT = 300
MAX_NOTE = 2000
MAX_INSTRUCTION = 600
MAX_TEXT_VALUE = 200
REDACTED = "[redacted]"
OWNED_BY_SOFTWARE = "belongs to the machine, not to software"

_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_VERSION = re.compile(r"v?\d+(\.\d+)*([-+.][\w.]+)?", re.IGNORECASE)
_DOTTED_NUMBER = re.compile(r"v?\d+(\.\d+)*", re.IGNORECASE)
_URL = re.compile(r"([a-z][a-z0-9+.-]*://\S+|[\w-]+(\.[\w-]+)*\.[a-z]{2,}(:\d+)?(/\S*)?)", re.IGNORECASE)
_PATH_START = re.compile(r"(/|~|\./|\.\./|[A-Za-z]:[\\/])")
_SLUG = re.compile(r"[^a-z0-9]+")
REPHRASED_TYPES = frozenset({"entity", "bool", "date"})
_SECRETS = (
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(-----END [A-Z ]*PRIVATE KEY-----|$)"), REDACTED),
    (re.compile(r"\beyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]{8,}"), REDACTED),
    (re.compile(
        r"\b(sk-[\w-]{20,}|gh[opsur]_[A-Za-z0-9]{30,}|github_pat_\w{30,}|(AKIA|ASIA)[0-9A-Z]{16}"
        r"|xox[abprs]-[A-Za-z0-9-]{10,}|AIza[\w-]{35})"
    ), REDACTED),
    (re.compile(r"\b(Bearer\s+)[\w.~+/=-]{16,}"), rf"\g<1>{REDACTED}"),
    (re.compile(r"\b([a-z][a-z0-9+.-]*://[^/\s:@]*:)[^/\s@]+@", re.IGNORECASE), rf"\g<1>{REDACTED}@"),
    (re.compile(
        r"((?:password|passwd|passphrase|secret|token|api[ _-]?key)[\w]*[\"']?"
        r"(?:\s*[:=]\s*|[^.\n]{0,40}?\bis\s+)[\"'`]?)"
        r"(?=[^\s\"'`]*[\d!@#$%^&*])[^\s\"'`]{5,}[^\s\"'`.,;]",
        re.IGNORECASE,
    ), rf"\g<1>{REDACTED}"),
)


class CheckedFact(NamedTuple):
    fact: FactOut
    attribute: Attribute


class Checked(NamedTuple):
    entities: dict[str, EntityOut]
    facts: list[CheckedFact]
    notes: list[NoteOut]
    instructions: list[InstructionOut]
    rejected: list[str]


def _is_ip(value: str) -> bool:
    try:
        ipaddress.ip_address(value)
    except ValueError:
        return False
    return True


def is_entity_name(name: str) -> bool:
    name = name.strip()
    return bool(
        name
        and len(name.split()) <= MAX_NAME_WORDS
        and not _is_ip(name)
        and "://" not in name
        and not _PATH_START.match(name)
        and not _DATE.search(name)
        and not _DOTTED_NUMBER.fullmatch(name)
    )


def value_matches(value: str, value_type: str) -> bool:
    value = value.strip()
    if not value or len(value) > MAX_TEXT_VALUE:
        return False
    if value_type == "ip":
        return _is_ip(value)
    if value_type == "port":
        return value.isdigit() and 0 < int(value) < 65536
    if value_type == "url":
        return bool(_URL.fullmatch(value))
    if value_type == "path":
        return "/" in value or "\\" in value or bool(_PATH_START.match(value))
    if value_type == "date":
        try:
            date.fromisoformat(value)
        except ValueError:
            return False
    if value_type == "number":
        try:
            float(value)
        except ValueError:
            return False
    if value_type == "bool":
        return value.casefold() in {"true", "false", "yes", "no"}
    if value_type == "version":
        return bool(_VERSION.fullmatch(value))
    if value_type == "entity":
        return is_entity_name(value)
    return True


def redact(text: str) -> str:
    for pattern, replacement in _SECRETS:
        text = pattern.sub(replacement, text)
    return text


def _flat(text: str) -> str:
    return " ".join(text.split()).casefold()


def check(
    extraction: Extraction,
    source: str,
    attributes: dict[str, Attribute],
    attribute_aliases: dict[str, str],
    known_entities: dict[str, str],
    instruction_source: str | None = None,
    project: str = "",
) -> Checked:
    rejected: list[str] = []
    entities: dict[str, EntityOut] = {}
    flat_source = _flat(source)
    captured = instruction_source is not None
    for entity in extraction.entities:
        if entity.kind not in ENTITY_KINDS or not is_entity_name(entity.name):
            rejected.append(f"entity {entity.name!r}")
            continue
        aliases = [alias for alias in entity.aliases if is_entity_name(alias)]
        named = any(_flat(name) in flat_source for name in (entity.name, *aliases))
        if captured and not named and normalize_name(entity.name) not in (*known_entities, normalize_name(project)):
            rejected.append(f"entity {entity.name!r}: not named in the source")
            continue
        entities.setdefault(normalize_name(entity.name), entity.model_copy(update={"aliases": aliases}))

    kinds = dict(known_entities)
    for norm, entity in entities.items():
        for name in (norm, *(normalize_name(alias) for alias in entity.aliases)):
            kinds.setdefault(name, entity.kind)
    names = set(kinds)

    facts: list[CheckedFact] = []
    for fact in extraction.facts:
        attribute = attribute_for(fact.attribute, fact.value_type, attributes, attribute_aliases)
        if not fact.quote.strip() or _flat(fact.quote) not in flat_source:
            reason = "quote is not in the source"
        elif normalize_name(fact.entity) not in names:
            reason = "unknown entity"
        elif attribute.name in MACHINE_FACTS and kinds[normalize_name(fact.entity)] in SOFTWARE_KINDS:
            reason = OWNED_BY_SOFTWARE
        elif not value_matches(fact.value, attribute.value_type):
            reason = f"value is not a {attribute.value_type}"
        elif REDACTED in fact.value:
            reason = "value is a removed secret"
        elif attribute.value_type not in REPHRASED_TYPES and _flat(fact.value) not in flat_source:
            reason = "value is not in the source"
        elif (
            attribute.value_type == "entity"
            and normalize_name(fact.value) not in names
            and _flat(fact.value) not in flat_source
        ):
            reason = "value is an unknown entity"
        elif not fact.statement.strip() or len(fact.statement) > MAX_STATEMENT:
            reason = "statement is empty or too long"
        elif not attribute.name:
            reason = "no attribute name"
        else:
            target = normalize_name(fact.value)
            if attribute.value_type == "entity" and target not in names:
                kind = TARGET_KINDS.get(attribute.name, "technology")
                entities[target] = EntityOut(name=fact.value.strip(), kind=kind)
                kinds[target] = kind
                names.add(target)
            basis = "stated" if fact.basis == "stated" else "inferred"
            facts.append(CheckedFact(fact.model_copy(update={"basis": basis}), attribute))
            continue
        rejected.append(f"fact {fact.entity!r} {fact.attribute!r} {fact.value!r}: {reason}")

    notes: list[NoteOut] = []
    for note in extraction.notes:
        if normalize_name(note.entity) in names and note.title.strip() and note.body.strip():
            notes.append(note.model_copy(update={"body": note.body.strip()[:MAX_NOTE]}))
        else:
            rejected.append(f"note {note.title!r}")

    instructions: list[InstructionOut] = []
    flat_asked = flat_source if instruction_source is None else _flat(instruction_source)
    for instruction in extraction.instructions:
        slug = _SLUG.sub("-", instruction.slug.casefold()).strip("-")
        quote = _flat(instruction.quote)
        asked_for = bool(quote) and quote in flat_asked
        if slug and asked_for and 0 < len(instruction.text.strip()) <= MAX_INSTRUCTION:
            instructions.append(instruction.model_copy(update={"slug": slug, "text": instruction.text.strip()}))
        else:
            rejected.append(f"instruction {instruction.slug!r}: quote is not in the source")

    return Checked(entities, facts, notes, instructions, rejected)


def ended_facts(answer: EndedFacts, source: str, offered: list[dict]) -> list[dict]:
    flat_source = _flat(source)
    return [
        offered[item.number - 1]
        for item in answer.ended
        if 0 < item.number <= len(offered) and item.quote.strip() and _flat(item.quote) in flat_source
    ]
