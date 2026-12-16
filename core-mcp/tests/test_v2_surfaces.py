import asyncio
import os
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastmcp.exceptions import ToolError

from app.infra import pg
from app.v2 import routes, store, tools

DB_URL = os.environ.get("CONTINUUM_TEST_DATABASE_URL")
needs_db = pytest.mark.skipif(not DB_URL, reason="CONTINUUM_TEST_DATABASE_URL not set")

LIST = """
import asyncio
from app.server import mcp

async def main():
    print(",".join(sorted(tool.name for tool in await mcp.list_tools())))
    print(",".join(sorted({route.path for route in mcp._additional_http_routes})))

asyncio.run(main())
"""


@pytest.mark.parametrize(("flag", "tool", "route"), [("0", "memory_delete", "/internal/memory/save"),
                                                     ("1", "memory_forget", "/internal/entities")])
def test_the_flag_chooses_one_set_of_tools_and_routes(flag, tool, route):
    env = {**os.environ, "CONTINUUM_MEMORY_V2": flag, "PYTHONPATH": "."}
    result = subprocess.run(
        [sys.executable, "-c", LIST], env=env, capture_output=True, text=True, timeout=60,
        cwd=Path(__file__).resolve().parents[1],
    )
    names, paths = result.stdout.strip().splitlines()[-2:]
    assert tool in names.split(",")
    assert route in paths.split(",")
    assert ("memory_forget" in names) is (flag == "1")
    assert ("/internal/memory/save" in paths) is (flag == "0")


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
        await store.delete_owner(conn, owner)
        await conn.execute("DELETE FROM project WHERE owner = $1", owner)

    run(clean)


async def atlas(conn, owner):
    await store.seed_attributes(conn, owner)
    entity = await store.ensure_entity(conn, owner, "atlas", "machine")
    attribute = await store.ensure_attribute(conn, owner, "os")
    await store.put_fact(
        conn, owner, entity, attribute, statement="s", quote="q", value_text="Ubuntu",
        valid_from=datetime(2026, 1, 1, tzinfo=timezone.utc),
    )
    return entity


@needs_db
def test_a_fact_can_be_seen_in_history_and_forgotten(run):
    async def work(conn, owner):
        await atlas(conn, owner)
        line = await tools.history(conn, owner, "atlas")
        fact_id = int(line.split("]")[0].removeprefix("[f"))
        await tools.forget(conn, owner, fact_id=fact_id)
        return line, await tools.history(conn, owner, "atlas")

    before, after = run(work)
    assert "os = Ubuntu (2026-01-01 to now" in before
    assert "to now" not in after


@needs_db
def test_saving_queues_a_job_and_an_instruction_is_written_at_once(run):
    async def work(conn, owner):
        await tools.save(conn, owner, "atlas runs Ubuntu", "webshop")
        await tools.save(conn, owner, "Use fish.", "global", kind="instruction", slug="shell rules")
        return await store.counts(conn, owner), await tools.index(conn, owner)

    counts, listing = run(work)
    assert (counts["pending_jobs"], counts["instructions"]) == (1, 1)
    assert "instruction shell-rules: Use fish." in listing


@needs_db
def test_forget_needs_exactly_one_target(run):
    async def work(conn, owner):
        with pytest.raises(ToolError):
            await tools.forget(conn, owner)

    run(work)


@needs_db
def test_the_dashboard_views_read_the_same_data(run):
    async def work(conn, owner):
        entity = await atlas(conn, owner)
        page = await routes.entity_page(conn, owner, entity)
        graph = await routes.graph(conn, owner, None)
        text = await routes.prompt_text(conn, owner, {"mode": "all"}, None)
        exported = await store.export(conn, owner)
        return page, graph, text, exported, await store.lint(conn, owner)

    page, graph, text, exported, lint = run(work)
    assert page["facts"][0]["value"] == "Ubuntu"
    assert [node["name"] for node in graph["nodes"]] == ["atlas"]
    assert "- os = Ubuntu" in text
    assert len(exported["facts"]) == 1
    assert [row["name"] for row in lint["thin_entities"]] == ["atlas"]
