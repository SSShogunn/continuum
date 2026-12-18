from typing import Literal

from fastmcp.exceptions import ToolError

from .. import auth
from ..infra import pg
from ..memory import projects
from ..memory.embeddings import embed
from . import jobs, render, store, validate
from .recall import TOOL, recall
from .registry import normalize_name

INSTRUCTIONS = """
Continuum is this user's persistent memory. It stores facts about things (machines, projects,
services, people), notes, and standing instructions, and keeps the history of each fact.

Call `memory_search` before answering anything that could depend on what you already know about the
user or their projects. Do this without being asked.

Save durable things with `memory_save`, written as plain sentences that name what they are about
("atlas now has Tailscale IP ..."). When we decide something, save it with the reason, naming the
project or thing it is about. State what stopped being true ("we dropped MongoDB"), so the old
fact is closed. For a rule about how you should behave, pass kind="instruction" and a short slug.
Pass the project's slug for anything about one codebase, or "global". Never save passwords or keys.
""".strip()


def _scope(project: str) -> str:
    return projects.project_slug(project)


async def save(conn, owner: str, text: str, project: str, kind: str = "note", slug: str | None = None) -> str:
    text = validate.redact(text.strip())
    if not text:
        raise ToolError("`text` is empty.")
    project = _scope(project)
    if project:
        await conn.execute("INSERT INTO project (owner, slug) VALUES ($1, $2) ON CONFLICT DO NOTHING", owner, project)
    if kind == "instruction":
        key = normalize_name(slug or "").replace(" ", "-")
        if not key:
            raise ToolError('An instruction needs a `slug`, for example "no-code-comments".')
        if len(text) > validate.MAX_INSTRUCTION:
            raise ToolError(f"An instruction can be at most {validate.MAX_INSTRUCTION} characters.")
        await store.put_instruction(conn, owner, key, text, project)
        return f"Saved instruction '{key}' ({project or 'global'})."
    job_ids = [
        await jobs.enqueue_text(conn, owner, part, source_kind="save", project=project)
        for part in jobs.chunks(text)
    ]
    return f"Queued for memory (job {', '.join(map(str, job_ids))}). It will be searchable shortly."


async def search(conn, owner: str, query: str, project: str = "", all_projects: bool = False) -> str:
    result = await recall(
        conn, owner, query, embed=embed, project=_scope(project), limits=TOOL, all_projects=all_projects
    )
    return render.facts_and_notes(result, with_ids=True, with_bodies=True) or "No memory found."


async def history(conn, owner: str, entity: str) -> str:
    entity_id = await store.find_entity(conn, owner, entity)
    if entity_id is None:
        raise ToolError(f"Nothing is known about '{entity}'.")
    lines = []
    for fact in await store.history(conn, owner, entity_id):
        until = fact["valid_to"].date().isoformat() if fact["valid_to"] else "now"
        lines.append(
            f"[f{fact['id']}] {fact['attribute']} = {fact['value']} "
            f"({fact['valid_from'].date().isoformat()} to {until}, {fact['basis']})"
        )
    return "\n".join(lines) or f"'{entity}' has no facts."


async def forget(
    conn, owner: str, fact_id: int | None = None, note_id: int | None = None, instruction: str | None = None,
) -> str:
    if sum(item is not None for item in (fact_id, note_id, instruction)) != 1:
        raise ToolError("Pass exactly one of `fact_id`, `note_id` or `instruction`.")
    if fact_id is not None:
        done = await conn.fetchval("SELECT now()")
        removed = await store.close_fact(conn, owner, fact_id, done)
    elif note_id is not None:
        removed = await store.delete_note(conn, owner, note_id)
    else:
        removed = await store.delete_instruction(conn, owner, instruction)
    if not removed:
        raise ToolError("Nothing matched.")
    return "Forgotten."


async def index(conn, owner: str, project: str = "", all_projects: bool = False) -> str:
    scope = None if all_projects else _scope(project)
    lines = [
        f"- {e['name']} ({e['kind']}{', ' + e['project'] if e['project'] else ''}): "
        f"{e['facts']} facts, {e['notes']} notes"
        for e in await store.list_entities(conn, owner, scope)
    ]
    rules = [
        f"- instruction {row['slug']}: {row['text']}"
        for row in await store.all_instructions(conn, owner)
        if all_projects or row["project"] in ("", scope)
    ]
    return "\n".join(lines + rules) or "Nothing is saved yet."


async def list_projects(conn, owner: str) -> str:
    rows = await store.project_counts(conn, owner)
    if not rows:
        return 'No projects yet. Use project="global" for things that hold everywhere.'
    return "\n".join(f"- {row['project']} ({row['entities']} entities)" for row in rows)


def register(mcp, nudge) -> None:
    async def call(operation, *args) -> str:
        async with pg.pool().acquire() as conn:
            return await operation(conn, auth.current_owner() or "", *args)

    @mcp.tool(description=(
        "Save something to long-term memory. `text` is plain sentences; facts, notes and instructions are "
        "worked out from it in the background. `project` is the project's slug, or \"global\". With "
        "kind=\"instruction\" and a `slug`, `text` is stored at once as a standing instruction."
    ))
    async def memory_save(
        text: str, project: str, kind: Literal["note", "instruction"] = "note", slug: str | None = None
    ) -> str:
        return await call(save, text, project, kind, slug)

    @mcp.tool(description=(
        "Look up what is known about the things named in `query`: current facts and notes, with ids. Use it "
        "whenever a message mentions a project, machine, person or past decision. `project` limits results "
        "to that project plus global; `all_projects` searches everything."
    ))
    async def memory_search(query: str, project: str = "", all_projects: bool = False) -> str:
        return await call(search, query, project, all_projects) + await nudge(auth.current_owner() or "")

    @mcp.tool(description="Every fact ever recorded about one thing, including ones no longer true.")
    async def memory_history(entity: str) -> str:
        return await call(history, entity)

    @mcp.tool(description=(
        "Remove something wrong. `fact_id` marks a fact as no longer true; `note_id` or `instruction` "
        "(its slug) deletes it. Ids are shown by memory_search and memory_history."
    ))
    async def memory_forget(
        fact_id: int | None = None, note_id: int | None = None, instruction: str | None = None
    ) -> str:
        return await call(forget, fact_id, note_id, instruction)

    @mcp.tool(description="The things memory knows about in a project (plus global), and its instructions.")
    async def memory_list(project: str = "", all_projects: bool = False) -> str:
        return await call(index, project, all_projects) + await nudge(auth.current_owner() or "")

    @mcp.tool(description="The account's projects. Reuse one of these slugs instead of inventing a new one.")
    async def memory_list_projects() -> str:
        return await call(list_projects)

    @mcp.resource("memory://context", description="The user's global standing instructions.")
    async def memory_context() -> str:
        async with pg.pool().acquire() as conn:
            rows = await store.instructions(conn, auth.current_owner() or "")
        return render.instructions(rows) or "No instructions saved yet."

    @mcp.prompt(description="Save what this session established.")
    async def session_summary() -> str:
        return (
            "Review this conversation and call `memory_save` once with plain sentences covering each durable "
            "fact, decision and change, naming what each is about and saying what stopped being true."
        )

    @mcp.prompt(description="Load what is known about a topic before starting on it.")
    async def load_context(topic: str) -> str:
        return f"Call `memory_search` with query='{topic}', then summarise what is relevant in a few sentences."
