import hashlib
import os
from datetime import datetime

from pydantic import BaseModel, Field

from ..memory import llm
from . import store
from .registry import SEED

PROMPT_VERSION = "3"
DEFAULT_DAILY_TOKENS = 2_000_000


class BudgetExceeded(RuntimeError):
    pass


class EntityOut(BaseModel):
    name: str
    kind: str = Field(description="person, organization, project, machine, service, technology, network or place")
    summary: str = ""
    aliases: list[str] = Field(default_factory=list, description="Other names the text uses for this same thing")


class FactOut(BaseModel):
    entity: str
    attribute: str
    value: str
    statement: str = Field(description="One sentence that states the fact on its own")
    quote: str = Field(description="The exact words of the text that state this fact")
    basis: str = Field(default="stated", description="stated or inferred")
    value_type: str = Field(default="text", description="Only used for an attribute that is not listed")
    valid_from: str | None = Field(default=None, description="ISO-8601 date the fact became true, if the text says")


class NoteOut(BaseModel):
    entity: str
    title: str
    body: str


class InstructionOut(BaseModel):
    slug: str
    text: str
    quote: str = Field(default="", description="The exact words of the text that ask for this behaviour")
    scope: str = Field(default="global", description="global or project")


class Extraction(BaseModel):
    entities: list[EntityOut] = Field(default_factory=list)
    facts: list[FactOut] = Field(default_factory=list)
    notes: list[NoteOut] = Field(default_factory=list)
    instructions: list[InstructionOut] = Field(default_factory=list)


_PROMPT = """Turn the text below into long-term memory. Return only what will still matter weeks from now.
Returning nothing is a normal answer.

entities: things that can have more than one fact about them. Never make an entity out of an IP
address, port, date, version, path, URL or sentence. Those are values.

facts: one value of one attribute of one entity. Reuse the listed entity and attribute names.
Relations point from the dependent thing to its host, for example Caddy runs_on atlas.
The value of an entity attribute must be the name of an entity.
`quote` must be copied exactly from the text.

Record every value the text states, including URLs, ports and paths.

notes: a how-to, or a decision with its reasons, that does not fit in one fact. Never write a note
that only repeats a fact.

instructions: only when the text tells the assistant how to behave from now on. A command or
procedure for one particular system is a note, never an instruction. Copy the words that ask for it
into `quote`.

Never record passwords, tokens or keys.

Attributes (name, how many values, value type):
{attributes}

Entities already known:
{entities}

Reference date: {reference}
{project}
--- TEXT ---
{text}
"""


async def build_prompt(conn, owner: str, text: str, project: str, reference_time: datetime) -> str:
    mentioned = await store.names_within(conn, owner, text)
    known, _ = await store.list_attributes(conn, owner)
    attributes = {attribute.name: attribute for attribute in SEED}
    for name in await store.attributes_in_use(conn, owner, [row["id"] for row in mentioned]):
        attributes[name] = known[name]
    entities = sorted({f"- {row['name']} ({row['kind']})" for row in mentioned})
    return _PROMPT.format(
        attributes="\n".join(f"- {a.name}: {a.cardinality}, {a.value_type}" for a in attributes.values()),
        entities="\n".join(entities) or "(none)",
        reference=reference_time.date().isoformat(),
        project=f"This text comes from the project {project}." if project else "",
        text=text,
    )


def cache_key(owner: str, model: str, project: str, text: str) -> str:
    parts = "\x1f".join((owner, model, PROMPT_VERSION, project, text))
    return hashlib.sha256(parts.encode("utf-8")).hexdigest()


async def extract(
    conn, owner: str, text: str, *, project: str = "", reference_time: datetime, call=None
) -> Extraction:
    model = os.environ.get("CONTINUUM_FACT_EXTRACTION_MODEL", "")
    key = cache_key(owner, model, project, text)
    cached = await store.cache_get(conn, key)
    if cached is not None:
        return Extraction.model_validate_json(cached)

    limit = int(os.environ.get("CONTINUUM_LLM_DAILY_TOKENS", DEFAULT_DAILY_TOKENS))
    if await store.tokens_used_today(conn) >= limit:
        raise BudgetExceeded(f"Daily token limit of {limit} reached")

    prompt = await build_prompt(conn, owner, text, project, reference_time)
    result, tokens_in, tokens_out = await (call or llm.structured_with_usage)(prompt, Extraction)
    await store.cache_put(
        conn, owner, key, model, PROMPT_VERSION, result.model_dump_json(), tokens_in, tokens_out
    )
    return result
