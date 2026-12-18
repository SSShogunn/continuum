import asyncio
import os
import uuid
from datetime import datetime, timezone

import pytest

from app.infra import pg
from app.memory import registry, store

DB_URL = os.environ.get("CONTINUUM_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DB_URL, reason="CONTINUUM_TEST_DATABASE_URL not set")

OCT_16 = datetime(2026, 10, 16, tzinfo=timezone.utc)
OCT_31 = datetime(2026, 10, 31, tzinfo=timezone.utc)
DEC_07 = datetime(2026, 12, 7, tzinfo=timezone.utc)


@pytest.fixture(scope="module")
def loop():
    os.environ["CONTINUUM_DATABASE_URL"] = DB_URL or ""
    loop = asyncio.new_event_loop()
    loop.run_until_complete(pg.start())
    yield loop
    loop.run_until_complete(pg.stop())
    loop.close()


class Memory:
    def __init__(self, loop, owner):
        self.loop = loop
        self.owner = owner

    def run(self, operation, *args, **kwargs):
        async def call():
            async with pg.pool().acquire() as conn:
                return await operation(conn, self.owner, *args, **kwargs)

        return self.loop.run_until_complete(call())

    def entity(self, name, kind="machine"):
        return self.run(store.ensure_entity, name, kind)

    def attribute(self, name):
        return self.run(store.ensure_attribute, name)

    def fact(self, entity_id, attribute, value, at, **kwargs):
        kwargs.setdefault("value_entity_id" if isinstance(value, int) else "value_text", value)
        return self.run(
            store.put_fact, entity_id, self.attribute(attribute),
            statement=f"{attribute} is {value}", quote=str(value), valid_from=at, **kwargs,
        )

    def current(self, entity_id, attribute):
        return [f["value"] for f in self.run(store.current_facts, [entity_id]) if f["attribute"] == attribute]

    def timeline(self, entity_id):
        return [(f["value"], f["valid_from"], f["valid_to"]) for f in self.run(store.history, entity_id)]


@pytest.fixture
def memory(loop):
    memory = Memory(loop, f"test_{uuid.uuid4().hex[:12]}")
    memory.run(store.seed_attributes)
    yield memory
    memory.run(store.delete_owner)


def test_newer_value_replaces_a_single_valued_fact_and_keeps_history(memory):
    atlas = memory.entity("atlas")
    assert memory.fact(atlas, "tailscale_ip", "192.0.2.10", OCT_16) == "inserted"
    assert memory.fact(atlas, "tailscale_ip", "192.0.2.20", OCT_31) == "superseded"
    assert memory.current(atlas, "tailscale_ip") == ["192.0.2.20"]
    assert memory.timeline(atlas) == [
        ("192.0.2.20", OCT_31, None),
        ("192.0.2.10", OCT_16, OCT_31),
    ]


def test_replaying_an_older_value_never_makes_it_current(memory):
    atlas = memory.entity("atlas")
    memory.fact(atlas, "tailscale_ip", "192.0.2.20", OCT_31)
    assert memory.fact(atlas, "tailscale_ip", "192.0.2.10", OCT_16) == "history"
    assert memory.fact(atlas, "tailscale_ip", "192.0.2.10", OCT_16) == "ignored"
    assert memory.current(atlas, "tailscale_ip") == ["192.0.2.20"]
    assert len(memory.timeline(atlas)) == 2


def test_older_value_arriving_between_two_values_trims_the_timeline(memory):
    atlas = memory.entity("atlas")
    memory.fact(atlas, "os", "Ubuntu 22.04", OCT_16)
    memory.fact(atlas, "os", "Ubuntu 26.04", DEC_07)
    assert memory.fact(atlas, "os", "Ubuntu 24.04", OCT_31) == "history"
    assert memory.timeline(atlas) == [
        ("Ubuntu 26.04", DEC_07, None),
        ("Ubuntu 24.04", OCT_31, DEC_07),
        ("Ubuntu 22.04", OCT_16, OCT_31),
    ]


def test_the_same_value_is_confirmed_not_duplicated(memory):
    atlas = memory.entity("atlas")
    memory.fact(atlas, "os", "Ubuntu 24.04", OCT_16)
    assert memory.fact(atlas, "os", "  ubuntu   24.04 ", OCT_31) == "confirmed"
    assert len(memory.timeline(atlas)) == 1


def test_many_valued_attributes_accumulate(memory):
    pgadmin = memory.entity("pgadmin", "service")
    memory.fact(pgadmin, "bind_ip", "192.0.2.20", OCT_31)
    memory.fact(pgadmin, "bind_ip", "127.0.0.1", DEC_07)
    assert memory.current(pgadmin, "bind_ip") == ["127.0.0.1", "192.0.2.20"]


def test_a_closed_fact_is_not_revived_by_an_old_source(memory):
    atlas = memory.entity("atlas")
    memory.fact(atlas, "shell", "fish", OCT_16)
    fact_id = memory.run(store.current_facts, [atlas])[0]["id"]
    assert memory.run(store.close_fact, fact_id, DEC_07)
    assert memory.fact(atlas, "shell", "fish", OCT_31) == "ignored"
    assert memory.current(atlas, "shell") == []


def test_relations_are_found_from_both_ends(memory):
    atlas = memory.entity("atlas")
    caddy = memory.entity("Caddy", "service")
    memory.fact(caddy, "runs_on", atlas, OCT_16)
    facts = memory.run(store.current_facts, [atlas])
    assert [(f["entity"], f["attribute"], f["value"]) for f in facts] == [("Caddy", "runs_on", "atlas")]


def test_names_and_aliases_resolve_to_one_entity(memory):
    postgres = memory.entity("Postgres", "technology")
    memory.run(store.add_alias, "PostgreSQL", postgres)
    assert memory.entity("  postgres ", "technology") == postgres
    assert memory.entity("postgresql", "technology") == postgres


def test_concurrent_writers_create_one_entity_and_one_current_value(memory, loop):
    async def write(index):
        async with pg.pool().acquire() as conn:
            entity_id = await store.ensure_entity(conn, memory.owner, "Grafana", "service")
            attribute = await store.ensure_attribute(conn, memory.owner, "version")
            await store.put_fact(
                conn, memory.owner, entity_id, attribute, statement="version", quote="v",
                value_text=f"1.{index}", valid_from=OCT_16,
            )
            return entity_id

    async def write_all():
        return await asyncio.gather(*(write(i) for i in range(8)))

    ids = set(loop.run_until_complete(write_all()))
    assert len(ids) == 1
    assert len(memory.current(ids.pop(), "version")) == 1


def test_sources_notes_and_instructions_are_not_duplicated(memory):
    first, created = memory.run(store.add_source, "save", "atlas runs Caddy")
    again, created_again = memory.run(store.add_source, "capture", "atlas runs Caddy")
    assert (again, created, created_again) == (first, True, False)

    atlas = memory.entity("atlas")
    note = memory.run(store.put_note, atlas, "Echo stereo", "first draft")
    assert memory.run(store.put_note, atlas, "echo  STEREO", "second draft") == note

    memory.run(store.put_instruction, "no-comments", "Never add comments.")
    memory.run(store.put_instruction, "no-comments", "Never add code comments.")

    async def count(conn, owner):
        return await conn.fetchval("SELECT count(*) FROM instruction WHERE owner = $1", owner)

    assert memory.run(count) == 1


@pytest.mark.parametrize(
    "raw,expected",
    [("Tailnet IP", "tailscale_ip"), ("operating-system", "os"), ("Binds To", "bind_ip"), ("colour", "colour")],
)
def test_attribute_names_are_normalised(raw, expected):
    assert registry.normalize_attribute(raw) == expected


def test_unknown_attributes_default_to_many_values(memory):
    assert memory.attribute("favourite colour").cardinality == "many"
    assert memory.attribute("tailnet_ip") == registry.Attribute("tailscale_ip", "one", "ip")
