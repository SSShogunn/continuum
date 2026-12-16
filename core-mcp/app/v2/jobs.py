import asyncio
import logging
from datetime import datetime, time, timedelta, timezone

from ..infra import db, pg
from . import store, validate
from .extract import BudgetExceeded
from .upsert import ingest

logger = logging.getLogger("continuum.jobs")

CHUNK_CHARS = 6000
MAX_ATTEMPTS = 3
RETRY_SECONDS = 60
IDLE_SECONDS = 2
STALE_SECONDS = 600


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


async def enqueue_capture(conn, owner: str, transcript: str, project: str = "") -> list[int]:
    return [
        await enqueue_text(conn, owner, part, source_kind="capture", project=project)
        for part in chunks(validate.redact(transcript))
    ]


def _next_day() -> datetime:
    tomorrow = datetime.now(timezone.utc).date() + timedelta(days=1)
    return datetime.combine(tomorrow, time(0, 5), timezone.utc)


async def run_once(conn, *, call=None, embed=None) -> bool:
    job = await store.claim_job(conn, STALE_SECONDS)
    if job is None:
        return False
    payload = job["payload"]
    try:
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
