import asyncio
import contextlib
import json
import logging
import os
import signal
import time
from datetime import datetime, timezone
from . import auth
from .infra import db, pg
from .infra import redis as redis_infra
from .memory import embeddings, kg, memory, projects, prompt, search, taxonomy
from .memory.embeddings import embed
from .memory.hook_session import HookSession
import httpx
from dotenv import load_dotenv
from pathlib import Path
from contextlib import asynccontextmanager
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.middleware import Middleware, MiddlewareContext
from mcp.types import Icon
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse, Response

load_dotenv()


ICON_PATH = Path(__file__).parent / "icons" / "logo.svg"

GITHUB_RELEASES_BASE = "https://github.com/SSShogunn/continuum/releases/download"
# The bootstraps are the only files a person is ever meant to look at (they're
# what curl|node / irm|node fetches by hand) — kept on their own release so that
# page shows just the script, not the payload it silently downloads.
SCRIPT_RELEASE_BASE = os.environ.get(
    "CONTINUUM_SCRIPT_RELEASE_BASE", f"{GITHUB_RELEASES_BASE}/hooks-latest"
).rstrip("/")
PAYLOAD_RELEASE_BASE = os.environ.get(
    "CONTINUUM_PAYLOAD_RELEASE_BASE", f"{GITHUB_RELEASES_BASE}/hooks-payload"
).rstrip("/")

# Node only, as of the rewrite off Python: install_hook.js/uninstall_hook.js
# are run directly (curl|node / irm|node), the rest are fetched silently by
# them and by the background updater.
BOOTSTRAP_SCRIPTS = (
    "install_hook.js",
    "uninstall_hook.js",
)
PAYLOAD_SCRIPTS = (
    "continuum_context_inject.js",
    "continuum_session_capture.js",
    "continuum_self_update.js",
)
PUBLIC_SCRIPTS = BOOTSTRAP_SCRIPTS + PAYLOAD_SCRIPTS


logging.basicConfig(
    level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s"
)
logger = logging.getLogger("continuum")


REVOCATION_POLL_SECONDS = int(os.environ.get("CONTINUUM_REVOCATION_POLL_SECONDS", "30"))
HOOK_VERSION_POLL_SECONDS = int(os.environ.get("CONTINUUM_HOOK_VERSION_POLL_SECONDS", "300"))
HOOK_SEEN_TTL_SECONDS = 35 * 24 * 3600

# Set by _poll_latest_hook_version(). None until the first successful poll —
# _hook_nudge() treats that as "don't know yet" and stays quiet rather than
# telling everyone they're outdated.
_latest_hook_version: str | None = None


async def _poll_revoked_jtis() -> None:
    while True:
        await auth.flush_token_usage()
        await auth.refresh_revoked_jtis()
        await asyncio.sleep(REVOCATION_POLL_SECONDS)


async def _poll_latest_hook_version() -> None:
    """version.json is stamped with the release commit SHA by
    .github/workflows/release-hooks.yml onto the same hooks-payload release the
    hook scripts themselves are served from — so this and what a hook reports
    in X-Continuum-Hook-Version always come from the same source, with nobody
    hand-maintaining a version number anywhere."""
    global _latest_hook_version
    url = f"{PAYLOAD_RELEASE_BASE}/version.json"
    while True:
        try:
            async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
                response = await client.get(url)
                response.raise_for_status()
                _latest_hook_version = response.json().get("version")
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("Failed to refresh latest hook version: %r", exc)
        await asyncio.sleep(HOOK_VERSION_POLL_SECONDS)


@asynccontextmanager
async def lifespan(server: "FastMCP"):
    await pg.start()
    await redis_infra.start()
    await db.start()
    await memory.start()
    await embeddings.warm()
    await auth.refresh_revoked_jtis()
    poll_task = asyncio.create_task(_poll_revoked_jtis())
    hook_version_task = asyncio.create_task(_poll_latest_hook_version())
    try:
        yield {}
    finally:
        poll_task.cancel()
        hook_version_task.cancel()
        await auth.flush_token_usage()
        with contextlib.suppress(asyncio.CancelledError):
            await poll_task
        with contextlib.suppress(asyncio.CancelledError):
            await hook_version_task
        await memory.stop()
        await db.stop()
        await redis_infra.stop()
        await pg.stop()


class RequestLoggingMiddleware(Middleware):
    async def on_call_tool(self, context: MiddlewareContext, call_next):
        tool = context.message.name
        arguments = context.message.arguments
        owner = auth.current_owner()
        started = time.perf_counter()
        try:
            result = await call_next(context)
        except Exception as exc:
            duration = (time.perf_counter() - started) * 1000
            db.log_request(
                tool, arguments, "error", error=repr(exc), duration_ms=duration, owner=owner
            )
            raise
        duration = (time.perf_counter() - started) * 1000
        db.log_request(
            tool,
            arguments,
            "ok",
            response=str(getattr(result, "content", result)),
            duration_ms=duration,
            owner=owner,
        )
        return result


_INSTRUCTIONS = """
CRITICAL — Memory-First Protocol: Continuum is this user's persistent, personal memory. Before
answering ANY substantive message — including the very first of a new conversation — call
`memory_search` (or `memory_list` for a broad "what do you know about me" ask). Do this unprompted;
never ask whether to check memory, never answer from assumption when a search could surface it.
Memories are scoped to the caller's account alone. Auto-saving without asking is intended here.

## Memory rules

1. **Search proactively** — every conversation, every new topic. `memory_search` returns matching
   memories and facts; `memory_list` first for "what do you remember?".

2. **Every memory is global or belongs to one project.** Global is for what holds in
   every project: who the user is, their preferences, standing rules, machines; pass
   `project="global"` for those. Anything about a
   specific codebase (its decisions, bugs, commands, state) gets `project` set to that project's
   slug. `memory_save` refuses a new entry without an explicit `project`, so decide every time.
   The auto-context header names the current project ("project: <slug>"); use that slug. Without
   it, call `memory_list_projects` and reuse an existing slug — usually the repo's name.

3. **Pass `project` when searching or listing** so results cover that project plus global.
   `all_projects=True` searches everything.

4. **Pick a `category`**: rule, preference, decision, fact, howto, incident, environment, person,
   reference. Set a `recall` tier only to override the default: `always` = standing rule injected
   every message (default for `rule`), `relevance` = surfaced on semantic match, `manual` = explicit
   lookup only.

5. **Save at boundaries, batched** — not mid-stream; one call per topic/entity, `content` lean.

6. **Update, don't duplicate.** Names are unique per account. Reuse a `name` to overwrite,
   `supersedes=["old"]` when replacing a differently-named entry, `memory_save` with `append` to
   add a line. Names: kebab-case, descriptive.
""".strip()

_jwt_verifier = auth.build_verifier()

mcp = FastMCP(
    "Continuum",
    instructions=_INSTRUCTIONS,
    lifespan=lifespan,
    icons=[
        Icon(
            src="https://continuum-mcp.sshogunn.org/icon.svg", mimeType="image/svg+xml"
        )
    ],
    auth=_jwt_verifier,
)
mcp.add_middleware(RequestLoggingMiddleware())


@mcp.custom_route("/icon.svg", methods=["GET"])
async def serve_app_icon(request: Request) -> Response:
    return Response(ICON_PATH.read_bytes(), media_type="image/svg+xml")


def _script_route(name: str):
    """Public, and a redirect rather than a file read: the scripts live in the
    repo's `hooks/` directory and are published as assets on two rolling
    GitHub releases (via .github/workflows/release-hooks.yml) — `hooks-latest`
    for the `install-hook`/`uninstall-hook` bootstraps a person actually runs,
    `hooks-payload` for the `continuum_*`/`install_hook.py`/`uninstall_hook.py`
    Python files those bootstraps and the background updater fetch silently.
    Splitting them keeps the release page a person lands on limited to the
    script they were told to run, not its implementation. Nothing about the
    install flow depends on what this container happens to have on disk, and
    downloads go through GitHub's release CDN rather than raw.githubusercontent.com,
    which rate-limits under load. These URLs stay flat at the root even though
    the files sit in a subdirectory — already-installed hooks fetch their own
    updates through them. Only the hook's credentials are secret, and they
    never travel through here."""
    base = SCRIPT_RELEASE_BASE if name in BOOTSTRAP_SCRIPTS else PAYLOAD_RELEASE_BASE

    async def serve_script(request: Request) -> Response:
        return RedirectResponse(f"{base}/{name}", status_code=302)

    serve_script.__name__ = f"serve_{name.replace('-', '_').replace('.', '_')}"
    return serve_script


for _script_name in PUBLIC_SCRIPTS:
    mcp.custom_route(f"/{_script_name}", methods=["GET"])(_script_route(_script_name))


def _check_internal_secret(request: Request) -> bool:
    secret = os.environ.get("CONTINUUM_INTERNAL_SECRET", "")
    return bool(secret) and request.headers.get("X-Internal-Secret") == secret


async def _record_hook_ping(request: Request, clerk_id: str) -> None:
    """Best-effort: a hook script that just proved it can reach us records the
    version it's running, so `_hook_nudge` can tell an installed-but-outdated
    hook apart from one that was never installed at all. Never raises — a
    Redis hiccup here must not break the hook response it rides along with."""
    version = request.headers.get("x-continuum-hook-version") or "unknown"
    try:
        await redis_infra.pool().set(f"hookseen:{clerk_id}", version, ex=HOOK_SEEN_TTL_SECONDS)
    except Exception:
        logger.exception("Failed to record hook ping for owner=%s", clerk_id)


async def _hook_nudge(clerk_id: str) -> str:
    """One line to append to memory_search/memory_list — the tools Continuum's
    own instructions say get called at the start of every conversation — so a
    user without a working hook eventually hears about it from the model
    itself, without nagging on every single tool call."""
    if not await memory.get_hook_context_enabled(clerk_id):
        return ""
    try:
        seen = await redis_infra.pool().get(f"hookseen:{clerk_id}")
    except Exception:
        return ""
    if seen is None:
        return (
            "\n\n[Continuum: no auto-context hook detected for this account. Tell the user they "
            "can install one for automatic memory injection and session capture — instructions "
            "are on the dashboard's Connections page.]"
        )
    if _latest_hook_version and seen.decode() != _latest_hook_version:
        return (
            "\n\n[Continuum: the installed hook is outdated. Tell the user to run /continuum-update "
            "to refresh it.]"
        )
    return ""


async def _json_body(request: Request) -> dict | None:
    try:
        body = await request.json()
    except (json.JSONDecodeError, UnicodeDecodeError, ValueError):
        return None
    return body if isinstance(body, dict) else None


@mcp.custom_route("/.well-known/oauth-authorization-server", methods=["GET"])
async def oauth_discovery(request: Request) -> Response:
    backend = os.environ.get("CONTINUUM_BACKEND_PUBLIC_URL", "").rstrip("/")
    if not backend:
        return Response("OAuth not configured", status_code=404)
    return JSONResponse(
        {
            "issuer": backend,
            "authorization_endpoint": f"{backend}/oauth/authorize",
            "token_endpoint": f"{backend}/oauth/token",
            "registration_endpoint": f"{backend}/oauth/register",
            "device_authorization_endpoint": f"{backend}/oauth/device_authorization",
            "revocation_endpoint": f"{backend}/oauth/revoke",
            "response_types_supported": ["code"],
            "grant_types_supported": [
                "authorization_code",
                "urn:ietf:params:oauth:grant-type:device_code",
                "refresh_token",
            ],
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": ["none"],
            "scopes_supported": ["mcp"],
        }
    )


def _projects_param(value: str | None) -> list[str] | None:
    if value is None or value == ALL_PROJECTS:
        return None
    return [value]


ALL_PROJECTS = "__all__"


@mcp.custom_route("/internal/memory", methods=["GET"])
async def internal_memory(request: Request) -> Response:
    if not _check_internal_secret(request):
        return Response("Forbidden", status_code=403)
    clerk_id = request.query_params.get("clerk_id", "")
    project = request.query_params.get("project", ALL_PROJECTS)
    entries = await memory.list_full(clerk_id, projects=_projects_param(project))
    return JSONResponse({
        "project": project,
        "projects": await projects.list_projects(clerk_id),
        "entries": entries,
    })


@mcp.custom_route("/internal/projects", methods=["GET"])
async def internal_projects(request: Request) -> Response:
    if not _check_internal_secret(request):
        return Response("Forbidden", status_code=403)
    clerk_id = request.query_params.get("clerk_id", "")
    global_count = len(await memory.list_entries(owner=clerk_id, projects=[""]))
    return JSONResponse({"global": global_count, "projects": await projects.list_projects(clerk_id)})


@mcp.custom_route("/internal/graph", methods=["GET"])
async def internal_graph(request: Request) -> Response:
    if not _check_internal_secret(request):
        return Response("Forbidden", status_code=403)
    clerk_id = request.query_params.get("clerk_id", "")
    project = request.query_params.get("project", ALL_PROJECTS)
    data = await kg.graph(clerk_id, _projects_param(project))
    return JSONResponse({
        "project": project,
        "projects": await projects.list_projects(clerk_id),
        "nodes": data["nodes"],
        "edges": data["edges"],
    })


@mcp.custom_route("/internal/prompt", methods=["POST"])
async def internal_prompt(request: Request) -> Response:
    if not _check_internal_secret(request):
        return Response("Forbidden", status_code=403)
    body = await _json_body(request)
    if body is None:
        return Response("Invalid JSON body", status_code=400)
    owner = body.get("clerk_id", "")
    scope = _projects_param(body.get("project", ALL_PROJECTS))
    mode = body.get("mode")
    if mode == "all":
        text = await prompt.build_full(owner, scope)
    elif mode == "search":
        text = await prompt.build_search(owner, body.get("query", ""), projects=scope)
    elif mode == "select":
        text = await prompt.build_selection(owner, body.get("names", []), projects=scope)
    elif mode == "entity":
        text = await prompt.build_entity(owner, body.get("entity", ""), projects=scope)
    else:
        return Response("Invalid mode", status_code=400)
    return JSONResponse({"prompt": text})


async def _hook_project(owner: str, body: dict) -> str:
    if isinstance(body.get("project"), str):
        return await projects.ensure(owner, body["project"])
    if body.get("git_remote") or body.get("repo_root"):
        return await projects.resolve(owner, body.get("git_remote"), body.get("repo_root"))
    legacy = body.get("workspace") or ""
    return await projects.ensure(owner, legacy) if legacy and legacy != "default" else ""


@mcp.custom_route("/hook/context", methods=["POST"])
async def hook_context(request: Request) -> Response:
    """Bearer-JWT-gated, low-latency context lookup for client-side automation
    (e.g. a Claude Code UserPromptSubmit hook) that wants to inject relevant
    memory into every message without going through a model-invoked tool call.
    Uses the same manual/OAuth JWTs already accepted by the MCP transport —
    mint one from the dashboard's Settings page. Returns {"context": null} when
    nothing clears the relevance gate, so irrelevant turns inject nothing."""
    if _jwt_verifier is None:
        return Response("Not configured", status_code=503)
    authz = request.headers.get("authorization", "")
    if not authz.lower().startswith("bearer "):
        return JSONResponse({"error": "Missing bearer token"}, status_code=401)
    access_token = await _jwt_verifier.verify_token(authz[7:].strip())
    if access_token is None:
        return JSONResponse({"error": "Invalid or expired token"}, status_code=401)
    await _record_hook_ping(request, access_token.client_id)
    if not await memory.get_hook_context_enabled(access_token.client_id):
        return JSONResponse({"context": None})

    body = await _json_body(request)
    if body is None:
        return Response("Invalid JSON body", status_code=400)
    owner = access_token.client_id
    project = await _hook_project(owner, body)
    # Hooks that send a session id get per-session dedup: standing rules once,
    # each memory/fact the first time it matches. Older hooks send none and keep
    # the inject-everything behaviour.
    session = HookSession.maybe(redis_infra.pool(), owner, body.get("session_id"))

    started = time.perf_counter()
    if body.get("event") == "session_start":
        result = await prompt.build_session_start_context(owner, project=project, session=session)
        db.log_request(
            "hook/context",
            {"event": "session_start", "project": project, "source": body.get("source")},
            "ok",
            response=json.dumps({"directives": result["directives"]}),
            duration_ms=(time.perf_counter() - started) * 1000,
            owner=owner,
        )
        return JSONResponse({"context": result["context"], "project": project})

    query = (body.get("query") or "").strip()
    if not query:
        return JSONResponse({"context": None, "project": project})
    result = await prompt.build_hook_context(
        owner, query, project=project, recent=body.get("recent"), session=session
    )
    # Logged like a tool call so injections show up in the Activity view next to
    # real ones: without a record of what was auto-injected there is no way to
    # tell whether the hook is helping or just spending tokens.
    db.log_request(
        "hook/context",
        {"query": query[:200], "project": project, "expanded": result["expanded"]},
        "ok",
        response=json.dumps({
            "gate_passed": result["gate_passed"],
            "directives": result["directives"],
            "memories": result["memories"],
            "linked": result["linked"],
            "facts": result["facts"],
            "skipped_seen": result["skipped_seen"],
        }),
        duration_ms=(time.perf_counter() - started) * 1000,
        owner=owner,
    )
    return JSONResponse({"context": result["context"], "project": project})


@mcp.custom_route("/hook/session", methods=["POST"])
async def hook_session(request: Request) -> Response:
    """End-of-session capture. Takes a finished transcript and saves extracted
    memory entries directly, so writing to memory no longer depends on the model
    choosing to call `memory_save` mid-conversation. Returns immediately and does
    the extraction on the worker — a session-end hook must never block the client."""
    if _jwt_verifier is None:
        return Response("Not configured", status_code=503)
    authz = request.headers.get("authorization", "")
    if not authz.lower().startswith("bearer "):
        return JSONResponse({"error": "Missing bearer token"}, status_code=401)
    access_token = await _jwt_verifier.verify_token(authz[7:].strip())
    if access_token is None:
        return JSONResponse({"error": "Invalid or expired token"}, status_code=401)
    await _record_hook_ping(request, access_token.client_id)
    if not await memory.get_hook_context_enabled(access_token.client_id):
        return JSONResponse({"queued": False})

    body = await _json_body(request)
    if body is None:
        return Response("Invalid JSON body", status_code=400)
    transcript = (body.get("transcript") or "").strip()
    if not transcript:
        return JSONResponse({"queued": False})
    owner = access_token.client_id
    project = await _hook_project(owner, body)
    await redis_infra.pool().enqueue_job(
        "capture_session_job", owner, body.get("session_id") or "", transcript, project
    )
    return JSONResponse({"queued": True, "project": project})


@mcp.custom_route("/internal/memory/save", methods=["POST"])
async def internal_memory_save(request: Request) -> Response:
    """Create or update an entry from the dashboard, so memory is editable by hand
    and not only through a model's tool call. Goes through the same `memory.save`
    path as the MCP tool — re-embeds, re-schedules graph extraction, unarchives —
    so a hand-edited entry behaves identically to a model-written one."""
    if not _check_internal_secret(request):
        return Response("Forbidden", status_code=403)
    body = await _json_body(request)
    if body is None:
        return Response("Invalid JSON body", status_code=400)
    owner = body.get("clerk_id", "")
    name = (body.get("name") or "").strip()
    content = body.get("content") or ""
    if not name or not content:
        return Response("name and content are required", status_code=400)
    record = await memory.save(
        name,
        body.get("category") or "",
        (body.get("description") or content[:200]).strip(),
        content,
        owner=owner,
        project=await projects.ensure(owner, body.get("project") or ""),
        recall=body.get("recall"),
    )
    return JSONResponse(record)


@mcp.custom_route("/internal/memory/update", methods=["POST"])
async def internal_memory_update(request: Request) -> Response:
    if not _check_internal_secret(request):
        return Response("Forbidden", status_code=403)
    body = await _json_body(request)
    if body is None:
        return Response("Invalid JSON body", status_code=400)
    owner = body.get("clerk_id", "")
    names = body.get("names") or ([body["name"]] if body.get("name") else [])
    if not names:
        return Response("name or names required", status_code=400)
    if "recall" in body and taxonomy.recall_tier(body["recall"]) is None:
        return Response(f"Unknown recall tier '{body['recall']}'", status_code=400)
    if "category" in body and taxonomy.category_of(body["category"]) is None:
        return Response(f"Unknown category '{body['category']}'", status_code=400)
    target = await projects.ensure(owner, body["project"]) if "project" in body else None
    updated = []
    for name in names:
        found = True
        if "recall" in body:
            found = await memory.set_recall(name, body["recall"], owner=owner) is not None and found
        if "category" in body:
            found = await memory.set_category(name, body["category"], owner=owner) and found
        if target is not None:
            found = await memory.move(name, target, owner=owner) and found
        if found:
            updated.append(name)
    return JSONResponse({"updated": updated})


@mcp.custom_route("/internal/memory/review", methods=["GET"])
async def internal_memory_review(request: Request) -> Response:
    """Entries that read like standing rules but aren't filed as ones — a
    relevance/manual-tier memory whose text contains imperative statements
    ("never …", "always …", "unless explicitly asked"). Surfaced in the dashboard
    for the user to promote by hand; deliberately never reclassified on its own,
    since promoting something into every prompt is the user's call."""
    if not _check_internal_secret(request):
        return Response("Forbidden", status_code=403)
    clerk_id = request.query_params.get("clerk_id", "")
    project = request.query_params.get("project", ALL_PROJECTS)

    candidates = []
    for entry in await memory.list_full(clerk_id, projects=_projects_param(project)):
        if entry.get("recall") == "always" or entry.get("archived_at"):
            continue
        statements = taxonomy.rule_like_statements(f"{entry['description']}\n{entry['content']}")
        if statements:
            candidates.append({
                "name": entry["name"],
                "category": entry["category"],
                "project": entry["project"],
                "recall": entry.get("recall") or "relevance",
                "statements": statements,
            })
    return JSONResponse({"project": project, "candidates": candidates})


@mcp.custom_route("/internal/memory/delete", methods=["POST"])
async def internal_memory_delete(request: Request) -> Response:
    if not _check_internal_secret(request):
        return Response("Forbidden", status_code=403)
    body = await _json_body(request)
    if body is None:
        return Response("Invalid JSON body", status_code=400)
    owner = body.get("clerk_id", "")
    deleted = await memory.delete(body["name"], owner=owner)
    if deleted:
        await kg.prune_orphan_nodes(owner)
    return JSONResponse({"deleted": deleted})


@mcp.custom_route("/internal/memory/import", methods=["POST"])
async def internal_memory_import(request: Request) -> Response:
    if not _check_internal_secret(request):
        return Response("Forbidden", status_code=403)
    body = await _json_body(request)
    if body is None:
        return Response("Invalid JSON body", status_code=400)
    owner = body.get("clerk_id", "")
    default_project = body.get("project") or ""
    raw_entries = body.get("memories", [])

    imported = 0
    skipped: list[str] = []
    for i, entry in enumerate(raw_entries):
        if not isinstance(entry, dict) or not entry.get("name") or not entry.get("content"):
            skipped.append(entry.get("name") if isinstance(entry, dict) and entry.get("name") else f"#{i}")
            continue
        content = entry["content"]
        await memory.save(
            entry["name"],
            entry.get("category") or entry.get("type") or "",
            entry.get("description") or content[:200],
            content,
            owner=owner,
            project=await projects.ensure(owner, entry.get("project", default_project) or ""),
            recall=entry.get("recall"),
        )
        imported += 1

    return JSONResponse({"imported": imported, "skipped": skipped})


@mcp.custom_route("/internal/project/delete", methods=["POST"])
async def internal_project_delete(request: Request) -> Response:
    if not _check_internal_secret(request):
        return Response("Forbidden", status_code=403)
    body = await _json_body(request)
    if body is None:
        return Response("Invalid JSON body", status_code=400)
    owner = body.get("clerk_id", "")
    project = body.get("project") or ""
    if not project:
        return Response("Cannot delete global memory as a project", status_code=400)
    deleted = await projects.delete(owner, project)
    await kg.prune_orphan_nodes(owner)
    return JSONResponse({"deleted": deleted})


@mcp.custom_route("/internal/stats", methods=["GET"])
async def internal_stats(request: Request) -> Response:
    if not _check_internal_secret(request):
        return Response("Forbidden", status_code=403)
    clerk_id = request.query_params.get("clerk_id") or None
    stats = await db.get_stats(owner=clerk_id)
    stats["timeseries"] = await db.get_timeseries(owner=clerk_id)
    stats["latency_percentiles"] = await db.get_latency_percentiles(owner=clerk_id)
    return JSONResponse(stats)


@mcp.custom_route("/internal/stats/heatmap", methods=["GET"])
async def internal_stats_heatmap(request: Request) -> Response:
    if not _check_internal_secret(request):
        return Response("Forbidden", status_code=403)
    clerk_id = request.query_params.get("clerk_id") or None
    heatmap = await db.get_hourly_heatmap(owner=clerk_id)
    return JSONResponse({"heatmap": heatmap})


@mcp.custom_route("/internal/activity", methods=["GET"])
async def internal_activity(request: Request) -> Response:
    if not _check_internal_secret(request):
        return Response("Forbidden", status_code=403)
    clerk_id = request.query_params.get("clerk_id") or None
    limit = int(request.query_params.get("limit", "50"))
    tool = request.query_params.get("tool") or None
    status = request.query_params.get("status") or None
    activity = await db.get_recent_activity(owner=clerk_id, limit=limit, tool=tool, status=status)
    return JSONResponse({"activity": activity})


@mcp.custom_route("/internal/memory/stats", methods=["GET"])
async def internal_memory_stats(request: Request) -> Response:
    if not _check_internal_secret(request):
        return Response("Forbidden", status_code=403)
    clerk_id = request.query_params.get("clerk_id", "")
    stats = await memory.get_memory_stats(clerk_id)
    return JSONResponse(stats)


@mcp.custom_route("/internal/graph/stats", methods=["GET"])
async def internal_graph_stats(request: Request) -> Response:
    if not _check_internal_secret(request):
        return Response("Forbidden", status_code=403)
    clerk_id = request.query_params.get("clerk_id", "")
    project = request.query_params.get("project", ALL_PROJECTS)
    stats = await kg.get_graph_stats(clerk_id, _projects_param(project))
    return JSONResponse(stats)


@mcp.custom_route("/internal/account/export", methods=["GET"])
async def internal_account_export(request: Request) -> Response:
    if not _check_internal_secret(request):
        return Response("Forbidden", status_code=403)
    clerk_id = request.query_params.get("clerk_id", "")
    return JSONResponse({
        "format": "continuum-account-export",
        "version": "2",
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "projects": await projects.list_projects(clerk_id),
        "memories": await memory.list_full(clerk_id),
        "graph": await kg.graph(clerk_id),
    })


@mcp.custom_route("/internal/account/hook-settings", methods=["GET"])
async def internal_account_get_hook_settings(request: Request) -> Response:
    if not _check_internal_secret(request):
        return Response("Forbidden", status_code=403)
    clerk_id = request.query_params.get("clerk_id", "")
    if not clerk_id:
        return JSONResponse({"error": "clerk_id required"}, status_code=400)
    enabled = await memory.get_hook_context_enabled(clerk_id)
    return JSONResponse({"hook_context_enabled": enabled})


@mcp.custom_route("/internal/account/hook-settings", methods=["POST"])
async def internal_account_set_hook_settings(request: Request) -> Response:
    if not _check_internal_secret(request):
        return Response("Forbidden", status_code=403)
    body = await _json_body(request)
    if body is None:
        return Response("Invalid JSON body", status_code=400)
    clerk_id = body.get("clerk_id", "")
    if not clerk_id:
        return JSONResponse({"error": "clerk_id required"}, status_code=400)
    enabled = bool(body.get("hook_context_enabled", True))
    await memory.set_hook_context_enabled(clerk_id, enabled)
    return JSONResponse({"hook_context_enabled": enabled})


@mcp.custom_route("/internal/account/purge", methods=["POST"])
async def internal_account_purge(request: Request) -> Response:
    if not _check_internal_secret(request):
        return Response("Forbidden", status_code=403)
    body = await _json_body(request)
    if body is None:
        return Response("Invalid JSON body", status_code=400)
    clerk_id = body.get("clerk_id", "")
    if not clerk_id:
        return JSONResponse({"error": "clerk_id required"}, status_code=400)
    memories_deleted = await memory.delete_account(clerk_id)
    await kg.delete_account(clerk_id)
    requests_deleted = await db.delete_account(clerk_id)
    return JSONResponse({
        "memories_deleted": memories_deleted,
        "requests_deleted": requests_deleted,
    })


async def _redirect(request: Request) -> Response:
    target = os.environ.get("CONTINUUM_REDIRECT_URL")
    if not target:
        return Response("Not Found", status_code=404)
    return RedirectResponse(target)


mcp.custom_route("/", methods=["GET"])(_redirect)


def _search_scope(project: str, all_projects: bool) -> list[str] | None:
    return None if all_projects else prompt.scope_for(projects.project_slug(project))


def _where(entry: dict) -> str:
    return entry.get("project") or "global"


@mcp.tool
async def memory_save(
    name: str,
    content: str | None = None,
    category: str | None = None,
    description: str | None = None,
    project: str | None = None,
    append: str | None = None,
    recall: str | None = None,
    supersedes: list[str] | None = None,
) -> str:
    """Save or update a persistent memory entry so it can be recalled across sessions via memory_search. `name` is a unique slug per account — saving again with the same name overwrites that entry. `project` is required for a new entry: the project's slug (e.g. the repo name) for anything about that codebase, or "global" (or "") for facts that hold everywhere (identity, preferences, standing rules, machines). `category` is one of: rule, preference, decision, fact, howto, incident, environment, person, reference. `recall` overrides the delivery tier: "always" injects it into every message (the default for category "rule"), "relevance" surfaces it on semantic match, "manual" never auto-injects. `supersedes` lists existing names this entry replaces; they are archived. To change an existing entry without resending it, omit `content` and pass any of `append` (text added to the end), `recall`, `category`, or `project` (moves it)."""
    owner = auth.current_owner() or ""
    if content is None:
        if append is None and recall is None and category is None and project is None:
            raise ToolError("Pass `content` to save an entry, or `append`/`recall`/`category`/`project` to update one.")
        if await memory.get_entry(name, owner=owner) is None:
            raise ToolError(f"No memory entry named '{name}' — pass `content`, `category`, `description` and `project` to create it.")
        if append is not None:
            await memory.append(name, append, owner=owner)
        if recall is not None:
            try:
                await memory.set_recall(name, recall, owner=owner)
            except ValueError as exc:
                raise ToolError(str(exc))
        if category is not None:
            if taxonomy.category_of(category) is None:
                raise ToolError(f"Unknown category '{category}'. Use one of: {', '.join(taxonomy.CATEGORIES)}.")
            await memory.set_category(name, category, owner=owner)
        if project is not None:
            await memory.move(name, await projects.ensure(owner, project), owner=owner)
        return f"Updated memory '{name}'."
    if append is not None:
        raise ToolError("Pass either `content` or `append`, not both.")
    existing = await memory.get_entry(name, owner=owner)
    if project is None and existing is None:
        raise ToolError('`project` is required for a new entry: the project slug, or "global" for a fact that holds everywhere.')
    if not category or not description:
        raise ToolError("`category` and `description` are required when saving `content`.")
    if taxonomy.category_of(category) is None:
        raise ToolError(f"Unknown category '{category}'. Use one of: {', '.join(taxonomy.CATEGORIES)}.")
    target = existing["project"] if project is None else await projects.ensure(owner, project)
    record = await memory.save(
        name, category, description, content, owner=owner, project=target, supersedes=supersedes, recall=recall
    )
    if record.get("unchanged"):
        return f"Memory '{record['name']}' already has this exact content — nothing changed."
    return f"Saved memory '{record['name']}' ({_where(record)}, category={record['category']}, recall={record['recall']})."


@mcp.tool
async def memory_search(
    query: str,
    project: str = "",
    top_k: int = 5,
    category: str | None = None,
    all_projects: bool = False,
) -> str:
    """Semantically search saved memory entries and return the most relevant ones with their full content, plus matching knowledge-graph facts (single typed relationships between entities, outdated ones excluded) — often enough on their own for a narrow question like a config value, decision or status. `project` scopes the search to that project plus global entries; "global" (or "") searches global entries only; `all_projects=True` searches every project. Optionally filter by `category`. Each result is labelled with the project it belongs to.

    Call this proactively, not just at the start of a conversation — any time the current message
    references something that might already be known: a named project/machine/person, "my setup",
    "like we did before", "what did I decide about X", or any request that would benefit from prior
    context you don't already have in this conversation. When in doubt, search — it's cheap to find
    nothing, and expensive to silently re-ask the user for facts they already gave you."""
    owner = auth.current_owner() or ""
    scope = _search_scope(project, all_projects)
    query_embedding = await embed(query)
    results, facts = await asyncio.gather(
        memory.search(query, top_k=top_k, category=category, owner=owner, projects=scope, query_embedding=query_embedding),
        search.fact_search(owner, query, top_k=top_k, projects=scope, query_embedding=query_embedding),
    )
    nudge = await _hook_nudge(owner)
    if not results and not facts:
        return "No memory entries found." + nudge
    blocks = [
        f"## {r['name']} ({_where(r)}, category={r['category']}, recall={r['recall']}, score={r['score']:.3f})\n{r['description']}\n\n{r['content']}"
        for r in results
    ]
    if facts:
        blocks.append(
            "## Related facts\n"
            + "\n".join(
                f"- [{_where(f)}] {f['source']} {f['predicate']} {f['target']}: {f['fact']} (from {f['episode_name']})"
                for f in facts
            )
        )
    return "\n\n---\n\n".join(blocks) + nudge


@mcp.tool
async def memory_list(
    project: str = "",
    category: str | None = None,
    all_projects: bool = False,
    include_archived: bool = False,
) -> str:
    """List saved memory entries (name, project, category, recall tier, description, last updated) without their full content. `project` lists that project plus global entries; "global" (or "") lists global entries only; `all_projects=True` lists everything. Optionally filter by `category`. Set `include_archived=True` to also show entries archived via `supersedes`."""
    owner = auth.current_owner() or ""
    entries = await memory.list_entries(
        category=category, owner=owner, include_archived=include_archived,
        projects=_search_scope(project, all_projects),
    )
    nudge = await _hook_nudge(owner)
    if not entries:
        return "No memory entries found." + nudge
    return "\n".join(
        f"- [{_where(e)}] {e['name']} [{e['category']}]: {e['description']} (updated {e['updated_at']})"
        + (f" [recall={e['recall']}]" if e.get("recall") not in (None, "relevance") else "")
        + (f" (archived {e['archived_at']})" if e.get("archived_at") else "")
        for e in entries
    ) + nudge


@mcp.tool
async def memory_delete(name: str) -> str:
    """Delete a saved memory entry by name."""
    owner = auth.current_owner() or ""
    deleted = await memory.delete(name, owner=owner)
    if not deleted:
        raise ToolError(f"No memory entry named '{name}' found.")
    await kg.prune_orphan_nodes(owner)
    return f"Deleted memory '{name}'."


@mcp.tool
async def memory_list_projects() -> str:
    """List the account's projects with how many memories each holds. Reuse one of these slugs rather than inventing a near-duplicate."""
    rows = await projects.list_projects(auth.current_owner() or "")
    if not rows:
        return 'No projects yet. Global memories use project="global".'
    return "\n".join(f"- {r['project']} ({r['memories']} memories)" for r in rows)


@mcp.resource("memory://context")
async def memory_context() -> str:
    """Your current memory context — all saved facts about this user (global entries only). Not
    loaded automatically by most clients; read it explicitly, or prefer memory_search/memory_list for
    a query-scoped lookup instead of pulling the entire context."""
    owner = auth.current_owner() or ""
    entries = await memory.list_entries(owner=owner, projects=[""])
    if not entries:
        return "No memories saved yet for this user."
    blocks = [
        f"### {e['name']} [{e['category']}]\n{e['description']}\n(last updated {e['updated_at']})"
        for e in entries
    ]
    return "# Continuum Memory Context\n\n" + "\n\n".join(blocks)


@mcp.prompt()
async def session_summary() -> str:
    """Call this at the end of a session to save a structured summary of what was discussed and decided."""
    owner = auth.current_owner() or ""
    existing = await memory.list_entries(owner=owner)
    names = ", ".join(e["name"] for e in existing) if existing else "none yet"
    return (
        "Review this conversation and save a memory for each distinct fact, decision, preference, or project update "
        "you learned about the user. Use `memory_save` once per item — don't batch everything into one entry. "
        f"Existing memory slugs (don't duplicate): {names}. "
        "After saving, confirm to the user how many memories were saved or updated."
    )


@mcp.prompt()
async def load_context(topic: str) -> str:
    """Load relevant memories for a given topic before starting work on it."""
    return (
        f"Call `memory_search` with query='{topic}' and top_k=10, then summarize the relevant context "
        "you found in 2-3 sentences before proceeding. If nothing relevant is found, say so briefly."
    )


def _install_signal_handlers() -> None:
    def _handle(signum, _frame):
        logger.info(
            "Received %s — shutting down gracefully.", signal.Signals(signum).name
        )
        raise KeyboardInterrupt

    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            signal.signal(sig, _handle)
        except (ValueError, OSError):
            pass


if __name__ == "__main__":
    _install_signal_handlers()
    port = int(os.environ.get("CONTINUUM_PORT", "8788"))
    logger.info("Starting Continuum MCP server on 0.0.0.0:%d", port)
    try:
        mcp.run(transport="http", host="0.0.0.0", port=port)
    except KeyboardInterrupt:
        pass
    finally:
        logger.info("Continuum MCP server stopped.")
