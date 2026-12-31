import asyncio
import contextlib
import html
import json
import logging
import os
import signal
import time
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv
from fastmcp import FastMCP
from fastmcp.server.middleware import Middleware, MiddlewareContext
from mcp.types import Icon
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response

from . import auth
from .infra import db, pg
from .memory import embeddings, hook, jobs, projects, routes, store, tools
from .memory.embeddings import embed
from .redaction import redact

load_dotenv()


ICONS_DIR = Path(__file__).parent / "icons"
ICON_PATH = ICONS_DIR / "logo.svg"

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s"
)
logger = logging.getLogger("continuum")


REVOCATION_POLL_SECONDS = int(os.environ.get("CONTINUUM_REVOCATION_POLL_SECONDS", "30"))
HOOK_SEEN_TTL_SECONDS = 35 * 24 * 3600
MAX_CAPTURE_TURNS = 20


async def _poll_revoked_jtis() -> None:
    while True:
        await auth.flush_token_usage()
        await auth.refresh_revoked_jtis()
        await asyncio.sleep(REVOCATION_POLL_SECONDS)


@asynccontextmanager
async def lifespan(server: "FastMCP"):
    await pg.start()
    await db.start()
    await embeddings.warm()
    await auth.refresh_revoked_jtis()
    poll_task = asyncio.create_task(_poll_revoked_jtis())
    job_task = asyncio.create_task(jobs.run_forever())
    try:
        yield {}
    finally:
        poll_task.cancel()
        await auth.flush_token_usage()
        with contextlib.suppress(asyncio.CancelledError):
            await poll_task
        job_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await job_task
        await db.stop()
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


_jwt_verifier = auth.build_verifier()

mcp = FastMCP(
    "Continuum",
    instructions=tools.INSTRUCTIONS,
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


@mcp.custom_route("/favicon.ico", methods=["GET"])
async def serve_favicon(request: Request) -> Response:
    return Response((ICONS_DIR / "favicon.ico").read_bytes(), media_type="image/x-icon")


@mcp.custom_route("/apple-touch-icon.png", methods=["GET"])
async def serve_touch_icon(request: Request) -> Response:
    return Response((ICONS_DIR / "apple-icon.png").read_bytes(), media_type="image/png")


def _check_internal_secret(request: Request) -> bool:
    secret = os.environ.get("CONTINUUM_INTERNAL_SECRET", "")
    return bool(secret) and request.headers.get("X-Internal-Secret") == secret


async def _record_hook_ping(clerk_id: str) -> None:
    try:
        async with pg.pool().acquire() as conn:
            await store.record_hook_ping(conn, clerk_id)
    except Exception:
        logger.exception("Failed to record hook ping for owner=%s", clerk_id)


async def _hook_nudge(clerk_id: str) -> str:
    try:
        async with pg.pool().acquire() as conn:
            if not await store.hook_context_enabled(conn, clerk_id):
                return ""
            seen = await store.hook_seen(conn, clerk_id, HOOK_SEEN_TTL_SECONDS)
    except Exception:
        return ""
    if not seen:
        return (
            "\n\n[Continuum: no auto-context hook detected for this account. Tell the user the "
            "Continuum plugin for Claude Code adds automatic memory injection "
            "— setup is on the dashboard's Connections page.]"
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
            "revocation_endpoint": f"{backend}/oauth/revoke",
            "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": ["none"],
            "scopes_supported": ["mcp"],
        }
    )


async def _hook_project(owner: str, body: dict) -> str:
    if isinstance(body.get("project"), str):
        return await projects.ensure(owner, body["project"])
    if body.get("git_remote") or body.get("repo_root"):
        return await projects.resolve(owner, body.get("git_remote"), body.get("repo_root"))
    return ""


async def _hook_owner(request: Request) -> str | Response:
    if _jwt_verifier is None:
        return Response("Not configured", status_code=503)
    authz = request.headers.get("authorization", "")
    if not authz.lower().startswith("bearer "):
        return JSONResponse({"error": "Missing bearer token"}, status_code=401)
    access_token = await _jwt_verifier.verify_token(authz[7:].strip())
    if access_token is None:
        return JSONResponse({"error": "Invalid or expired token"}, status_code=401)
    return access_token.client_id


def _capture_turns(value: object) -> list[dict]:
    if not isinstance(value, list):
        return []
    return [
        {key: str(turn.get(key) or "") for key in ("id", "prompt", "answer")}
        for turn in value[:MAX_CAPTURE_TURNS]
        if isinstance(turn, dict) and turn.get("id")
    ]


@mcp.custom_route("/hook/capture", methods=["POST"])
async def hook_capture(request: Request) -> Response:
    owner = await _hook_owner(request)
    if isinstance(owner, Response):
        return owner
    body = await _json_body(request)
    if body is None:
        return Response("Invalid JSON body", status_code=400)
    session_id = str(body.get("session_id") or "")
    turns = _capture_turns(body.get("turns"))
    if not session_id or not turns:
        return JSONResponse({"error": "session_id and turns required"}, status_code=400)
    async with pg.pool().acquire() as conn:
        if not await store.hook_context_enabled(conn, owner):
            return JSONResponse({"queued": 0})
    project = await _hook_project(owner, body)
    started = time.perf_counter()
    async with pg.pool().acquire() as conn:
        queued = await jobs.enqueue_capture(conn, owner, session_id, turns, project=project)
    db.log_request(
        "hook/capture",
        {"turns": len(turns), "project": project},
        "ok",
        response=json.dumps({"queued": queued}),
        duration_ms=(time.perf_counter() - started) * 1000,
        owner=owner,
    )
    return JSONResponse({"queued": queued})


@mcp.custom_route("/hook/context", methods=["POST"])
async def hook_context(request: Request) -> Response:
    owner = await _hook_owner(request)
    if isinstance(owner, Response):
        return owner
    await _record_hook_ping(owner)
    async with pg.pool().acquire() as conn:
        if not await store.hook_context_enabled(conn, owner):
            return JSONResponse({"context": None})

    body = await _json_body(request)
    if body is None:
        return Response("Invalid JSON body", status_code=400)
    project = await _hook_project(owner, body)
    started = time.perf_counter()
    async with pg.pool().acquire() as conn:
        if body.get("event") == "session_start":
            result = await hook.session_start(conn, owner, project)
        else:
            result = await hook.prompt(
                conn, owner, project, (body.get("query") or "").strip(), embed=embed,
                recent=body.get("recent") or "",
                exclude=frozenset(str(item) for item in body.get("exclude") or []),
                digest=body.get("digest"),
            )
    logged = {"event": body.get("event"), "project": project}
    if body.get("log") is not False:
        logged["query"] = redact(body.get("query") or "")[:200]
    db.log_request(
        "hook/context",
        logged,
        "ok",
        response=json.dumps({"context": result["context"], "shown": result["shown"]}),
        duration_ms=(time.perf_counter() - started) * 1000,
        owner=owner,
    )
    return JSONResponse({**result, "project": project})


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


@mcp.custom_route("/internal/account/hook-settings", methods=["GET"])
async def internal_account_get_hook_settings(request: Request) -> Response:
    if not _check_internal_secret(request):
        return Response("Forbidden", status_code=403)
    clerk_id = request.query_params.get("clerk_id", "")
    if not clerk_id:
        return JSONResponse({"error": "clerk_id required"}, status_code=400)
    async with pg.pool().acquire() as conn:
        enabled = await store.hook_context_enabled(conn, clerk_id)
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
    async with pg.pool().acquire() as conn:
        await store.set_hook_context_enabled(conn, clerk_id, enabled)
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
    async with pg.pool().acquire() as conn:
        await store.delete_owner(conn, clerk_id)
    requests_deleted = await db.delete_account(clerk_id)
    return JSONResponse({"requests_deleted": requests_deleted})


async def _home(request: Request) -> Response:
    target = os.environ.get("CONTINUUM_REDIRECT_URL")
    link = f'<p><a href="{html.escape(target)}">About Continuum</a></p>' if target else ""
    return HTMLResponse(
        '<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Continuum</title>'
        '<link rel="icon" href="/favicon.ico" sizes="any">'
        '<link rel="icon" href="/icon.svg" type="image/svg+xml">'
        '<link rel="apple-touch-icon" href="/apple-touch-icon.png">'
        f"</head><body><h1>Continuum</h1><p>Memory server for AI assistants.</p>{link}</body></html>"
    )


mcp.custom_route("/", methods=["GET"])(_home)

tools.register(mcp, _hook_nudge)
routes.register(mcp, _check_internal_secret, _json_body, embed)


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
