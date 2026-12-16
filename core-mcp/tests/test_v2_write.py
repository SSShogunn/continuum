import asyncio
import os
import uuid
from datetime import datetime, timezone

import pytest

from app.infra import pg
from app.v2 import store, upsert, validate
from app.v2.extract import BudgetExceeded, EntityOut, Extraction, FactOut, InstructionOut, NoteOut

DB_URL = os.environ.get("CONTINUUM_TEST_DATABASE_URL")
needs_db = pytest.mark.skipif(not DB_URL, reason="CONTINUUM_TEST_DATABASE_URL not set")

OCT_16 = datetime(2026, 10, 16, tzinfo=timezone.utc)
OCT_31 = datetime(2026, 10, 31, tzinfo=timezone.utc)

ATLAS = EntityOut(name="atlas", kind="machine", summary="home server")
CADDY = EntityOut(name="Caddy", kind="service")


def ip_fact(ip, quote=None):
    return FactOut(
        entity="atlas", attribute="tailnet_ip", value=ip,
        statement=f"atlas has the Tailscale IP {ip}.", quote=quote or f"Tailscale IP {ip}",
    )


@pytest.fixture(scope="module")
def loop():
    os.environ["CONTINUUM_DATABASE_URL"] = DB_URL or ""
    loop = asyncio.new_event_loop()
    loop.run_until_complete(pg.start())
    yield loop
    loop.run_until_complete(pg.stop())
    loop.close()


class Writer:
    def __init__(self, loop, owner):
        self.loop = loop
        self.owner = owner
        self.prompts = []

    def run(self, operation, *args, **kwargs):
        async def call():
            async with pg.pool().acquire() as conn:
                return await operation(conn, self.owner, *args, **kwargs)

        return self.loop.run_until_complete(call())

    def ingest(self, text, extraction, at=OCT_16, **kwargs):
        async def call(prompt, model):
            self.prompts.append(prompt)
            return extraction, 100, 20

        async def embed(_):
            return [1.0] + [0.0] * 383

        return self.run(upsert.ingest, text, reference_time=at, call=call, embed=embed, **kwargs)

    def facts(self, name):
        entity_id = self.run(store.find_entity, name)
        return [(f["entity"], f["attribute"], f["value"]) for f in self.run(store.current_facts, [entity_id])]

    def rows(self, query):
        async def fetch(conn, owner):
            return [tuple(row) for row in await conn.fetch(query, owner)]

        return self.run(fetch)


@pytest.fixture
def writer(loop):
    writer = Writer(loop, f"test_{uuid.uuid4().hex[:12]}")
    yield writer
    writer.run(store.delete_owner)


@needs_db
def test_a_newer_source_replaces_the_old_ip(writer):
    writer.ingest("atlas uses Tailscale IP 192.0.2.10", Extraction(entities=[ATLAS], facts=[ip_fact("192.0.2.10")]))
    report = writer.ingest(
        "atlas moved to Tailscale IP 192.0.2.20",
        Extraction(entities=[ATLAS], facts=[ip_fact("192.0.2.20")]),
        at=OCT_31,
    )
    assert report.facts == {"superseded": 1}
    assert writer.facts("atlas") == [("atlas", "tailscale_ip", "192.0.2.20")]
    assert "- atlas (machine)" in writer.prompts[-1]


@needs_db
def test_relations_link_entities(writer):
    text = "Caddy runs on atlas"
    relation = FactOut(entity="Caddy", attribute="hosted_on", value="atlas", statement=text + ".", quote=text)
    writer.ingest(text, Extraction(entities=[CADDY, ATLAS], facts=[relation]))
    assert writer.facts("atlas") == [("Caddy", "runs_on", "atlas")]


@needs_db
def test_the_same_text_is_extracted_only_once(writer):
    extraction = Extraction(entities=[ATLAS], facts=[ip_fact("192.0.2.10")])
    writer.ingest("Tailscale IP 192.0.2.10", extraction)
    report = writer.ingest("Tailscale IP 192.0.2.10", extraction)
    assert len(writer.prompts) == 1
    assert report.facts == {"confirmed": 1}


@needs_db
def test_the_daily_token_limit_stops_new_calls(writer, monkeypatch):
    monkeypatch.setenv("CONTINUUM_LLM_DAILY_TOKENS", "0")
    with pytest.raises(BudgetExceeded):
        writer.ingest("atlas is a server", Extraction())
    assert writer.prompts == []


@needs_db
def test_an_alias_reuses_the_existing_entity(writer):
    postgres = EntityOut(name="Postgres", kind="technology", aliases=["PostgreSQL"])
    writer.ingest("Postgres, also called PostgreSQL", Extraction(entities=[postgres]))
    writer.ingest("PostgreSQL again", Extraction(entities=[EntityOut(name="PostgreSQL", kind="technology")]))
    assert writer.rows("SELECT name FROM entity WHERE owner = $1") == [("Postgres",)]


@needs_db
def test_short_names_match_whole_words_only(writer):
    writer.ingest("pg is a database", Extraction(entities=[EntityOut(name="pg", kind="technology")]))
    assert writer.run(store.names_within, "please upgrade the server") == []
    assert [row["name"] for row in writer.run(store.names_within, "restart pg, then retry")] == ["pg"]


@needs_db
def test_notes_and_instructions_are_stored(writer):
    extraction = Extraction(
        entities=[ATLAS],
        notes=[NoteOut(entity="atlas", title="Stereo setup", body="Pair both speakers, then combine them.")],
        instructions=[InstructionOut(slug="No Comments!", text="Never add code comments.")],
    )
    report = writer.ingest("Stereo setup for atlas. Never add code comments.", extraction)
    assert (report.notes, report.instructions) == (1, 1)
    assert writer.rows("SELECT slug, project FROM instruction WHERE owner = $1") == [("no-comments", "")]


@needs_db
@pytest.mark.parametrize("kind,notes", [("save", 1), ("capture", 0)])
def test_only_deliberate_saves_are_kept_when_nothing_is_extracted(writer, kind, notes):
    text = "A long remark about atlas that holds knowledge but yields no single fact at all, kept whole."
    writer.ingest(text, Extraction(entities=[ATLAS]), kind=kind)
    assert writer.rows("SELECT count(*) FROM note WHERE owner = $1") == [(notes,)]


@needs_db
def test_deleting_an_owner_removes_cached_extractions(writer):
    writer.ingest("atlas is a server", Extraction(entities=[ATLAS]))
    writer.run(store.delete_owner)
    assert writer.rows("SELECT count(*) FROM extraction_cache WHERE owner = $1") == [(0,)]


@pytest.mark.parametrize(
    "name",
    ["192.0.2.10", "2026-12-08", "Built 2026-12-08", "3.13", "/etc/caddy", "https://example.com",
     "planned daily system summary email script for the server"],
)
def test_values_and_sentences_are_not_entities(name):
    assert not validate.is_entity_name(name)


@pytest.mark.parametrize("name", ["atlas", "Caddy", "core-mcp", "Agents/Bidding UI", "Ubuntu 24"])
def test_real_names_are_entities(name):
    assert validate.is_entity_name(name)


@pytest.mark.parametrize(
    "value,value_type,ok",
    [("192.0.2.10", "ip", True), ("the tailnet", "ip", False), ("8788", "port", True), ("99999", "port", False),
     ("24.04", "version", True), ("latest", "version", False), ("example.com", "url", True),
     ("~/Projects", "path", True), ("yes", "bool", True), ("2026-13-01", "date", False)],
)
def test_values_must_match_their_type(value, value_type, ok):
    assert validate.value_matches(value, value_type) is ok


def test_facts_without_a_real_quote_are_dropped():
    extraction = Extraction(entities=[ATLAS], facts=[ip_fact("192.0.2.10", quote="words that are not there")])
    checked = validate.check(extraction, "atlas has Tailscale IP 192.0.2.10", {}, {}, set())
    assert checked.facts == []
    assert "quote is not in the source" in checked.rejected[0]
