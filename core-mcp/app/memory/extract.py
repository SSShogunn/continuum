import hashlib
import json
import os
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from ..prompts import load
from . import llm, store
from .registry import MACHINE_FACTS, SEED

DEFAULT_DAILY_TOKENS = 2_000_000
MAX_OFFERED_FACTS = 30
MAX_SHOWN_NOTES = 6


class BudgetExceeded(RuntimeError):
    pass


def daily_token_limit() -> int:
    return int(os.environ.get("CONTINUUM_LLM_DAILY_TOKENS", DEFAULT_DAILY_TOKENS))


Kind = Literal[
    "person", "organization", "project", "machine", "service", "technology", "network", "place"
]
ValueType = Literal["entity", "text", "ip", "port", "url", "path", "date", "number", "bool", "version"]


class EntityOut(BaseModel):
    name: str = Field(description="The bare name, without descriptive words such as project, service or box")
    kind: Kind
    summary: str = ""
    aliases: list[str] = Field(default_factory=list, description="Other names the text uses for this same thing")


class FactOut(BaseModel):
    entity: str = Field(description="A name listed in entities or already known, written the same way")
    attribute: str = Field(description="A listed attribute, or a new short snake_case one")
    value: str = Field(description="The value as the text writes it, or an entity name for a relation")
    statement: str = Field(description="One sentence that states the fact on its own")
    quote: str = Field(description="The exact words of the text that state this fact")
    basis: Literal["stated", "inferred"] = "stated"
    value_type: ValueType = Field(default="text", description="Only used for an attribute that is not listed")
    valid_from: str | None = Field(default=None, description="ISO-8601 date the fact became true, if the text says")


class NoteOut(BaseModel):
    entity: str
    title: str
    body: str


class InstructionOut(BaseModel):
    slug: str
    text: str
    quote: str = Field(default="", description="The exact words of the text that ask for this behaviour")
    scope: Literal["global", "project"] = "global"


class Extraction(BaseModel):
    entities: list[EntityOut] = Field(default_factory=list)
    facts: list[FactOut] = Field(default_factory=list)
    notes: list[NoteOut] = Field(default_factory=list)
    instructions: list[InstructionOut] = Field(default_factory=list)


class EndedFact(BaseModel):
    number: int = Field(description="The number of a listed fact")
    quote: str = Field(description="The exact words of the text that say it no longer holds")


class EndedFacts(BaseModel):
    ended: list[EndedFact] = Field(default_factory=list)


_ENDED_SYSTEM = load("ended_system")

_ENDED_PROMPT = load("ended_input")

_SYSTEM = load("extract_system")

_CAPTURE_SYSTEM = load("capture_system")

_PROMPT = load("extract_input")


async def shown_notes(conn, owner: str, text: str, project: str) -> list[dict]:
    subjects = [row["id"] for row in await store.names_within(conn, owner, text)]
    if project and (anchor := await store.find_entity(conn, owner, project)) is not None:
        subjects.append(anchor)
    return await store.recent_notes(conn, owner, subjects, MAX_SHOWN_NOTES)


async def build_prompt(
    conn, owner: str, text: str, project: str, reference_time: datetime, capture: bool = False
) -> str:
    mentioned = await store.names_within(conn, owner, text)
    known, _ = await store.list_attributes(conn, owner)
    attributes = {attribute.name: attribute for attribute in SEED}
    for name in await store.attributes_in_use(conn, owner, [row["id"] for row in mentioned]):
        attributes[name] = known[name]
    if capture:
        attributes.pop("status", None)
    entities = sorted({f"- {row['name']} ({row['kind']})" for row in mentioned})
    prompt = _PROMPT.format(
        attributes="\n".join(_attribute_line(attribute) for attribute in attributes.values()),
        entities="\n".join(entities) or "(none)",
        reference=reference_time.date().isoformat(),
        project=f"This text comes from the project {project}." if project else "",
        text=text,
    )
    if not capture:
        return prompt
    written = "\n".join(
        f"- {row['entity']}: {row['title']}\n  {row['body']}"
        for row in await shown_notes(conn, owner, text, project)
    )
    return f"Notes already written:\n{written or '(none)'}\n\n{prompt}"


def _attribute_line(attribute) -> str:
    owner = ", of the machine, never of software" if attribute.name in MACHINE_FACTS else ""
    return f"- {attribute.name}: {attribute.cardinality}, {attribute.value_type}{owner}"


def prompt_version(system: str = _SYSTEM, template: str = _PROMPT, answer: type[BaseModel] = Extraction) -> str:
    parts = (system, template, json.dumps(answer.model_json_schema(), sort_keys=True),
             os.environ.get("CONTINUUM_FACT_EXTRACTION_REASONING_EFFORT", "none"),
             *(_attribute_line(attribute) for attribute in SEED))
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()[:12]


_FEEDBACK = load("extract_retry")


def cache_key(
    owner: str, model: str, project: str, text: str, rejected: tuple[str, ...] = (), system: str = _SYSTEM
) -> str:
    parts = "\x1f".join((owner, model, prompt_version(system), project, text, *rejected))
    return hashlib.sha256(parts.encode("utf-8")).hexdigest()


async def _ask(
    conn, owner: str, key: str, version: str, system: str, prompt: str, answer, call=None, model: str = ""
):
    model = model or llm.model_name()
    cached = await store.cache_get(conn, key)
    if cached is not None:
        return answer.model_validate_json(cached)

    limit = daily_token_limit()
    if await store.tokens_used_today(conn) >= limit:
        raise BudgetExceeded(f"Daily token limit of {limit} reached")

    request = call(prompt, answer) if call else llm.structured_with_usage(prompt, answer, system, model)
    result, tokens_in, tokens_out = await request
    await store.cache_put(
        conn, owner, key, model, version, result.model_dump_json(), tokens_in, tokens_out
    )
    return result


async def extract(
    conn, owner: str, text: str, *, project: str = "", reference_time: datetime, call=None,
    rejected: tuple[str, ...] = (), capture: bool = False,
) -> Extraction:
    system = _CAPTURE_SYSTEM if capture else _SYSTEM
    prompt = await build_prompt(conn, owner, text, project, reference_time, capture)
    if rejected:
        prompt += _FEEDBACK.format(rejected="\n".join(f"- {item}" for item in rejected))
    model = llm.model_name(capture)
    key = cache_key(owner, model, project, text, rejected, system)
    return await _ask(conn, owner, key, prompt_version(system), system, prompt, Extraction, call, model)


async def find_ended(conn, owner: str, text: str, facts: list[dict], call=None) -> EndedFacts:
    listed = "\n".join(
        f"{number}. {fact['entity']} {fact['attribute']} {fact['value']}"
        for number, fact in enumerate(facts, 1)
    )
    prompt = _ENDED_PROMPT.format(facts=listed, text=text)
    version = prompt_version(_ENDED_SYSTEM, _ENDED_PROMPT, EndedFacts)
    key = cache_key(owner, llm.model_name(), version, prompt)
    return await _ask(conn, owner, key, version, _ENDED_SYSTEM, prompt, EndedFacts, call)
