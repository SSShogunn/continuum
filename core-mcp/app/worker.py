import logging

from arq import cron

from .infra import db, pg
from .infra import redis as redis_infra
from .memory import embeddings, kg

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s"
)
logger = logging.getLogger("continuum.worker")


async def build_graph_job(ctx, owner: str, name: str, text: str, reference_time_iso: str) -> None:
    await kg.extract(owner, name, text, reference_time_iso)


async def prune_request_logs_job(ctx) -> None:
    deleted = await db.prune()
    logger.info("Request log prune: %d row(s) removed", deleted)


async def startup(ctx) -> None:
    await pg.start()
    await redis_infra.start()
    await embeddings.warm()
    logger.info("Worker started")


async def shutdown(ctx) -> None:
    await redis_infra.stop()
    await pg.stop()
    logger.info("Worker stopped")


class WorkerSettings:
    functions = [build_graph_job]
    cron_jobs = [cron(prune_request_logs_job, hour=3, minute=0)]
    on_startup = startup
    on_shutdown = shutdown
    redis_settings = redis_infra.redis_settings()
