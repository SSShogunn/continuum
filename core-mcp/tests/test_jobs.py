import asyncio
import os
import uuid

import pytest

from app.infra import pg
from app.memory import jobs, store
from app.memory.extract import BudgetExceeded, EntityOut, FactOut

DB_URL = os.environ.get("CONTINUUM_TEST_DATABASE_URL")
needs_db = pytest.mark.skipif(not DB_URL, reason="CONTINUUM_TEST_DATABASE_URL not set")


def test_a_long_transcript_is_split_between_turns():
    turns = [f"user: {letter * 40}" for letter in "abcd"]
    parts = jobs.chunks("\n\n".join(turns), limit=100)
    assert len(parts) == 2
    assert "\n\n".join(parts) == "\n\n".join(turns)


def test_a_single_huge_turn_is_still_cut_to_size():
    assert [len(part) for part in jobs.chunks("x" * 250, limit=100)] == [100, 100, 50]


@pytest.fixture(scope="module")
def loop():
    os.environ["CONTINUUM_DATABASE_URL"] = DB_URL or ""
    loop = asyncio.new_event_loop()
    loop.run_until_complete(pg.start())
    yield loop
    loop.run_until_complete(pg.stop())
    loop.close()


@pytest.fixture
def run(loop, monkeypatch):
    monkeypatch.setenv("CONTINUUM_LLM_DAILY_TOKENS", "1000000000")
    owner = f"test_{uuid.uuid4().hex[:12]}"

    def run(operation):
        async def call():
            async with pg.pool().acquire() as conn:
                await conn.execute("UPDATE job SET run_after = now() + interval '1 day' WHERE owner <> $1", owner)
                return await operation(conn, owner)

        return loop.run_until_complete(call())

    yield run
    run(store.delete_owner)


async def embed(_):
    return [1.0] + [0.0] * 383


def state(conn, owner):
    return conn.fetch("SELECT status, attempts, payload->>'text' AS text FROM job WHERE owner = $1", owner)


@needs_db
def test_a_queued_save_is_written_and_marked_done(run):
    async def answer(prompt, model):
        fact = FactOut(entity="atlas", attribute="os", value="Ubuntu", statement="s", quote="atlas runs Ubuntu")
        return model(entities=[EntityOut(name="atlas", kind="machine")], facts=[fact]), 1, 1

    async def work(conn, owner):
        await jobs.enqueue_text(conn, owner, "atlas runs Ubuntu", source_kind="save")
        assert await jobs.run_once(conn, call=answer, embed=embed)
        assert await store.find_entity(conn, owner, "atlas")
        return await state(conn, owner)

    assert [(row["status"], row["attempts"]) for row in run(work)] == [("done", 1)]


@needs_db
def test_secrets_are_removed_before_a_job_is_stored(run):
    async def work(conn, owner):
        await jobs.enqueue_text(conn, owner, "user: my password is Sup3r-S3cret-Pass", source_kind="save")
        return await state(conn, owner)

    assert "S3cret" not in run(work)[0]["text"]


@needs_db
@pytest.mark.parametrize(("error", "attempts"), [(RuntimeError("boom"), 1), (BudgetExceeded("limit"), 0)])
def test_a_failed_job_waits_and_the_token_limit_costs_no_attempt(run, error, attempts):
    async def fail(prompt, model):
        raise error

    async def work(conn, owner):
        await jobs.enqueue_text(conn, owner, f"atlas runs Ubuntu {uuid.uuid4().hex}", source_kind="save")
        await jobs.run_once(conn, call=fail, embed=embed)
        assert not await jobs.run_once(conn, call=fail, embed=embed)
        return await state(conn, owner)

    assert [(row["status"], row["attempts"]) for row in run(work)] == [("queued", attempts)]
