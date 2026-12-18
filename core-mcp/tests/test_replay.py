import asyncio
import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.infra import pg
from app.memory import replay, store

DB_URL = os.environ.get("CONTINUUM_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DB_URL, reason="CONTINUUM_TEST_DATABASE_URL not set")

START = datetime(2026, 1, 1, tzinfo=timezone.utc)


@pytest.fixture(scope="module")
def loop():
    os.environ["CONTINUUM_DATABASE_URL"] = DB_URL or ""
    loop = asyncio.new_event_loop()
    loop.run_until_complete(pg.start())
    yield loop
    loop.run_until_complete(pg.stop())
    loop.close()


@pytest.fixture
def run(loop):
    owner = f"test_{uuid.uuid4().hex[:12]}"

    def run(operation):
        async def call():
            async with pg.pool().acquire() as conn:
                return await operation(conn, owner)

        return loop.run_until_complete(call())

    yield run

    async def clean(conn, owner):
        await conn.execute("DELETE FROM memory WHERE owner = $1", owner)
        await store.delete_owner(conn, owner)

    run(clean)


async def remember(conn, owner, age, name, content, project="", recall="relevance"):
    when = START + timedelta(days=age)
    await conn.execute(
        "INSERT INTO memory (owner, name, category, project, recall, description, content, created_at, updated_at) "
        "VALUES ($1, $2, 'note', $3, $4, $2, $5, $6, $6)",
        owner, name, project, recall, content, when,
    )


async def seed(conn, owner):
    await remember(conn, owner, 2, "newer", "atlas now runs Debian.")
    await remember(conn, owner, 1, "older", "atlas runs Ubuntu.", project="home")
    await remember(conn, owner, 3, "rule", "Always answer in English.", recall="always")
    await remember(conn, owner, 4, "login", "The demo password is hunter2.")
    await remember(conn, owner, 5, "office", "The work build runs on Jenkins.", project="work")
    await remember(conn, owner, 6, "unwanted", "Something to leave out.")
    await remember(conn, owner, 7, "home-rule", "Reply briefly.", project="home", recall="always")
    await remember(conn, owner, 8, "work-rule", "Use the work VPN.", project="work", recall="always")


def names(rows):
    return [row["name"] for row in rows]


async def queued(conn, owner):
    return await conn.fetch(
        "SELECT kind, payload->>'text' AS text, payload->>'project' AS project, "
        "payload->>'source_kind' AS source_kind, (payload->>'reference_time')::timestamptz AS at "
        "FROM job WHERE owner = $1 ORDER BY id",
        owner,
    )


def test_only_chosen_projects_are_planned_and_passwords_are_held_back(run):
    async def work(conn, owner):
        await seed(conn, owner)
        planned = await replay.plan(conn, owner, ["home"], ["unwanted"])
        return planned, await queued(conn, owner)

    planned, jobs = run(work)

    assert names(planned.instructions) == ["rule", "home-rule"]
    assert names(planned.extract) == ["older", "newer"]
    assert names(planned.held) == ["login"]
    assert jobs == []
    assert "hunter2" not in replay.describe(planned)


def test_applying_queues_oldest_first_and_saves_rules_without_the_model(run):
    async def work(conn, owner):
        await seed(conn, owner)
        planned = await replay.plan(conn, owner, ["home"], ["unwanted"])
        count = await replay.apply(conn, owner, planned)
        return count, await queued(conn, owner), await store.all_instructions(conn, owner)

    count, jobs, instructions = run(work)

    assert count == 2
    assert [(job["text"], job["project"]) for job in jobs] == [
        ("atlas runs Ubuntu.", "home"), ("atlas now runs Debian.", "")
    ]
    assert {(job["kind"], job["source_kind"]) for job in jobs} == {("replay", "replay")}
    assert jobs[0]["at"] == START + timedelta(days=1)
    assert [(row["slug"], row["text"]) for row in instructions] == [
        ("rule", "Always answer in English."), ("home-rule", "Reply briefly.")
    ]


def test_standing_rules_from_every_project_but_the_skipped_ones(run):
    async def work(conn, owner):
        await seed(conn, owner)
        return await replay.plan(
            conn, owner, [], [], all_projects=True, skip_projects=["work"], standing_only=True
        )

    planned = run(work)

    assert names(planned.instructions) == ["rule", "home-rule"]
    assert planned.extract == []
    assert planned.held == []
