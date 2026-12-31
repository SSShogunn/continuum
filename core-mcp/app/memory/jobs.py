import asyncio
import logging
import re
from datetime import datetime, time, timedelta, timezone

from ..infra import db, pg
from . import store, validate
from .extract import BudgetExceeded, daily_token_limit
from .upsert import ingest

logger = logging.getLogger("continuum.jobs")

CHUNK_CHARS = 6000
MAX_ATTEMPTS = 3
RETRY_SECONDS = 60
IDLE_SECONDS = 2
STALE_SECONDS = 600
CAPTURE_IDLE_SECONDS = 600
CAPTURE_PROMPT_CHARS = 2500
CAPTURE_ANSWER_CHARS = 3000
CAPTURE_MIN_CHARS = 120
CAPTURE_TOKEN_SHARE = 0.5
_TURN_TAGS = re.compile(r"</?(user|assistant)>")


def chunks(text: str, limit: int = CHUNK_CHARS) -> list[str]:
    parts: list[str] = []
    current = ""
    for turn in text.split("\n\n"):
        while len(turn) > limit:
            parts += [current] if current else []
            parts.append(turn[:limit])
            current, turn = "", turn[limit:]
        if current and len(current) + len(turn) + 2 > limit:
            parts.append(current)
            current = turn
        else:
            current = f"{current}\n\n{turn}" if current else turn
    return [part for part in [*parts, current] if part.strip()]


async def enqueue_text(
    conn, owner: str, text: str, *, source_kind: str, project: str = "",
    reference_time: datetime | None = None, job_kind: str = "extract",
) -> int:
    when = reference_time or datetime.now(timezone.utc)
    payload = {
        "text": validate.redact(text),
        "source_kind": source_kind,
        "project": project,
        "reference_time": when.isoformat(),
    }
    return await store.enqueue_job(conn, owner, job_kind, payload)


def capture_turn(prompt: str, answer: str) -> str:
    blocks = []
    for role, text, limit in (("user", prompt, CAPTURE_PROMPT_CHARS), ("assistant", answer, CAPTURE_ANSWER_CHARS)):
        cleaned = validate.redact(_TURN_TAGS.sub("", text).strip())[:limit]
        if cleaned:
            blocks.append(f"<{role}>\n{cleaned}\n</{role}>")
    return "\n".join(blocks)


async def enqueue_capture(conn, owner: str, session_id: str, turns: list[dict], *, project: str = "") -> int:
    added = 0
    async with conn.transaction():
        await store.lock_session(conn, owner, session_id)
        seen = await store.captured_turn_ids(conn, owner, session_id)
        for turn in turns:
            text = capture_turn(turn["prompt"], turn["answer"])
            if not text or turn["id"] in seen:
                continue
            seen.add(turn["id"])
            added += 1
            job = await store.open_capture_job(conn, owner, session_id, project)
            if job and len(job["payload"]["text"]) + len(text) + 2 <= CHUNK_CHARS:
                payload = job["payload"]
                payload["text"] += f"\n\n{text}"
                payload["turn_ids"].append(turn["id"])
                await store.reschedule_job(conn, job["id"], CAPTURE_IDLE_SECONDS, payload)
                continue
            if job:
                await store.reschedule_job(conn, job["id"], 0, job["payload"])
            payload = {
                "text": text,
                "source_kind": "capture",
                "project": project,
                "session_id": session_id,
                "turn_ids": [turn["id"]],
                "reference_time": datetime.now(timezone.utc).isoformat(),
            }
            job_id = await store.enqueue_job(conn, owner, "extract", payload)
            await store.reschedule_job(conn, job_id, CAPTURE_IDLE_SECONDS, payload)
    return added


def _next_day() -> datetime:
    tomorrow = datetime.now(timezone.utc).date() + timedelta(days=1)
    return datetime.combine(tomorrow, time(0, 5), timezone.utc)


async def run_once(conn, *, call=None, embed=None) -> bool:
    job = await store.claim_job(conn, STALE_SECONDS)
    if job is None:
        return False
    payload = job["payload"]
    try:
        capture = payload["source_kind"] == "capture"
        if capture and await store.tokens_used_today(conn) >= daily_token_limit() * CAPTURE_TOKEN_SHARE:
            raise BudgetExceeded("Daily token share for automatic capture reached")
        if not capture or len(payload["text"]) >= CAPTURE_MIN_CHARS:
            await ingest(
                conn, job["owner"], payload["text"], kind=payload["source_kind"], project=payload["project"],
                reference_time=datetime.fromisoformat(payload["reference_time"]), call=call, embed=embed,
            )
    except BudgetExceeded as exc:
        await store.retry_job(conn, job["id"], _next_day(), str(exc), attempts=job["attempts"] - 1, failed=False)
    except Exception as exc:
        logger.exception("Job %s failed (attempt %d)", job["id"], job["attempts"])
        later = datetime.now(timezone.utc) + timedelta(seconds=RETRY_SECONDS * 2 ** (job["attempts"] - 1))
        await store.retry_job(
            conn, job["id"], later, repr(exc), attempts=job["attempts"], failed=job["attempts"] >= MAX_ATTEMPTS
        )
    else:
        await store.finish_job(conn, job["id"])
    return True


async def run_forever() -> None:
    pruned_on = None
    while True:
        try:
            today = datetime.now(timezone.utc).date()
            if pruned_on != today:
                await db.prune()
                pruned_on = today
            async with pg.pool().acquire() as conn:
                worked = await run_once(conn)
        except Exception:
            logger.exception("Job loop error")
            worked = False
        if not worked:
            await asyncio.sleep(IDLE_SECONDS)
