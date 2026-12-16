import json
from datetime import datetime, timezone

from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from ..infra import pg
from . import jobs, render, store
from .recall import TOOL, recall


def _json(payload: dict) -> Response:
    return Response(json.dumps(payload, default=str), media_type="application/json")


def _scope(value: str | None) -> str | None:
    return None if value in (None, "__all__") else value


async def entity_page(conn, owner: str, entity_id: int) -> dict | None:
    found = await store.get_entities(conn, owner, [entity_id])
    if not found:
        return None
    return {
        "entity": found[0],
        "facts": await store.history(conn, owner, entity_id),
        "notes": await store.ranked_notes(conn, owner, [entity_id], None),
    }


async def graph(conn, owner: str, project: str | None) -> dict:
    return {
        "nodes": await store.list_entities(conn, owner, project),
        "edges": await store.relations(conn, owner, project),
    }


async def prompt_text(conn, owner: str, body: dict, embed) -> str | None:
    project = _scope(body.get("project", "__all__"))
    mode = body.get("mode")
    if mode == "search":
        found = await recall(
            conn, owner, body.get("query", ""), embed=embed, project=project or "", limits=TOOL,
            all_projects=project is None,
        )
        return render.facts_and_notes(found, with_bodies=True)
    entities = await store.list_entities(conn, owner, project)
    if mode == "entity":
        wanted = {str(body.get("entity", "")).casefold()}
    elif mode == "select":
        wanted = {str(name).casefold() for name in body.get("names", [])}
    elif mode == "all":
        wanted = None
    else:
        return None
    sections = []
    for entity in entities:
        if wanted is not None and entity["name"].casefold() not in wanted:
            continue
        page = await entity_page(conn, owner, entity["id"])
        lines = [f"## {entity['name']} ({entity['kind']})"]
        lines += [f"- {f['attribute']} = {f['value']}" for f in page["facts"] if f["valid_to"] is None]
        lines += [f"### {note['title']}\n{note['body']}" for note in page["notes"]]
        sections.append("\n".join(lines))
    rules = await store.all_instructions(conn, owner)
    if mode == "all" and rules:
        sections.insert(0, "## Instructions\n" + render.instructions(rules))
    return "\n\n".join(sections)


def register(mcp, allowed, read_body, embed) -> None:
    def route(path: str, method: str):
        def decorate(handler):
            @mcp.custom_route(path, methods=[method])
            async def guarded(request: Request) -> Response:
                if not allowed(request):
                    return Response("Forbidden", status_code=403)
                if method == "GET":
                    body = dict(request.query_params)
                else:
                    body = await read_body(request)
                    if body is None:
                        return Response("Invalid JSON body", status_code=400)
                owner = body.get("clerk_id") or ""
                if not owner:
                    return JSONResponse({"error": "clerk_id required"}, status_code=400)
                async with pg.pool().acquire() as conn:
                    result = await handler(conn, owner, body)
                return Response("Not found", status_code=404) if result is None else _json(result)

            return handler

        return decorate

    @route("/internal/entities", "GET")
    async def entities(conn, owner, body):
        return {
            "entities": await store.list_entities(conn, owner, _scope(body.get("project"))),
            "instructions": await store.all_instructions(conn, owner),
            "projects": await store.project_counts(conn, owner),
        }

    @route("/internal/entity", "GET")
    async def entity(conn, owner, body):
        return await entity_page(conn, owner, int(body["id"])) if str(body.get("id", "")).isdigit() else None

    @route("/internal/projects", "GET")
    async def project_list(conn, owner, body):
        return {"projects": await store.project_counts(conn, owner)}

    @route("/internal/graph", "GET")
    async def entity_graph(conn, owner, body):
        return await graph(conn, owner, _scope(body.get("project")))

    @route("/internal/graph/stats", "GET")
    async def graph_stats(conn, owner, body):
        data = await graph(conn, owner, _scope(body.get("project")))
        return {"nodes": len(data["nodes"]), "edges": len(data["edges"])}

    @route("/internal/memory/stats", "GET")
    async def memory_stats(conn, owner, body):
        return await store.counts(conn, owner)

    @route("/internal/lint", "GET")
    async def upkeep(conn, owner, body):
        return await store.lint(conn, owner)

    @route("/internal/account/export", "GET")
    async def account_export(conn, owner, body):
        return {
            "format": "continuum-account-export",
            "version": "3",
            "exported_at": datetime.now(timezone.utc).isoformat(),
            **await store.export(conn, owner),
        }

    @route("/internal/prompt", "POST")
    async def rendered_prompt(conn, owner, body):
        text = await prompt_text(conn, owner, body, embed)
        return None if text is None else {"prompt": text}

    @route("/internal/memory/import", "POST")
    async def import_text(conn, owner, body):
        queued, skipped = 0, []
        for position, entry in enumerate(body.get("memories", [])):
            content = entry.get("content") if isinstance(entry, dict) else None
            if not content:
                skipped.append(f"#{position}")
                continue
            project = entry.get("project") or body.get("project") or ""
            for part in jobs.chunks(content):
                await jobs.enqueue_text(conn, owner, part, source_kind="import", project=project)
            queued += 1
        return {"imported": queued, "skipped": skipped}

    @route("/internal/fact/forget", "POST")
    async def forget_fact(conn, owner, body):
        now = datetime.now(timezone.utc)
        return {"forgotten": await store.close_fact(conn, owner, int(body.get("fact_id") or 0), now)}

    @route("/internal/note/delete", "POST")
    async def forget_note(conn, owner, body):
        return {"deleted": await store.delete_note(conn, owner, int(body.get("note_id") or 0))}

    @route("/internal/instruction/delete", "POST")
    async def forget_instruction(conn, owner, body):
        return {"deleted": await store.delete_instruction(conn, owner, body.get("slug") or "")}

    @route("/internal/project/delete", "POST")
    async def remove_project(conn, owner, body):
        if not body.get("project"):
            return None
        return {"deleted": await store.delete_project(conn, owner, body["project"])}
