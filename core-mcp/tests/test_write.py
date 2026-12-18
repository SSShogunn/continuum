import asyncio
import os
import uuid
from datetime import datetime, timezone

import pytest

from app.infra import pg
from app.memory import store, upsert, validate
from app.memory.extract import BudgetExceeded, EndedFact, EndedFacts, EntityOut, Extraction, FactOut, InstructionOut, NoteOut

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

    def ingest(self, text, extraction, at=OCT_16, ends=(), **kwargs):
        async def call(prompt, model):
            if model is EndedFacts:
                lines = [line for line in prompt.splitlines() if line.split(". ", 1)[-1] in ends]
                numbers = [int(line.split(".")[0]) for line in lines]
                return EndedFacts(ended=[EndedFact(number=n, quote=text) for n in numbers]), 50, 5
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
def writer(loop, monkeypatch):
    monkeypatch.setenv("CONTINUUM_LLM_DAILY_TOKENS", "1000000000")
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
    note = NoteOut(entity="pg", title="What it is", body="pg is the database.")
    extraction = Extraction(entities=[EntityOut(name="pg", kind="technology")], notes=[note])
    writer.ingest("pg is a database", extraction)
    assert writer.run(store.names_within, "please upgrade the server") == []
    assert [row["name"] for row in writer.run(store.names_within, "restart pg, then retry")] == ["pg"]


@needs_db
def test_notes_and_instructions_are_stored(writer):
    extraction = Extraction(
        entities=[ATLAS],
        notes=[NoteOut(entity="atlas", title="Stereo setup", body="Pair both speakers, then combine them.")],
        instructions=[InstructionOut(slug="No Comments!", text="Never add code comments.", quote="Never add code comments.")],
    )
    report = writer.ingest("Stereo setup for atlas. Never add code comments.", extraction)
    assert (report.notes, report.instructions) == (1, 1)
    assert writer.rows("SELECT slug, project FROM instruction WHERE owner = $1") == [("no-comments", "")]


@needs_db
def test_the_text_is_kept_as_a_note_when_nothing_is_extracted(writer):
    text = "A long remark about atlas that holds knowledge but yields no single fact at all, kept whole."
    writer.ingest(text, Extraction(entities=[ATLAS]))
    assert writer.rows("SELECT count(*) FROM note WHERE owner = $1") == [(1,)]


@needs_db
def test_a_note_without_any_entity_goes_on_the_project(writer):
    text = "Budget rule: skip raises when spend reaches the stop threshold, because the monthly budget is the pacing gate."
    writer.ingest(text, Extraction(), project="ads")
    assert writer.rows("SELECT e.name, e.kind FROM note n JOIN entity e ON e.id = n.entity_id WHERE n.owner = $1") == [
        ("ads", "project")
    ]


@needs_db
def test_a_note_without_any_entity_or_project_is_not_kept(writer):
    text = "Budget rule: skip raises when spend reaches the stop threshold, because the monthly budget is the pacing gate."
    writer.ingest(text, Extraction())
    assert writer.rows("SELECT count(*) FROM note WHERE owner = $1") == [(0,)]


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
    checked = validate.check(extraction, "atlas has Tailscale IP 192.0.2.10", {}, {}, {})
    assert checked.facts == []
    assert "quote is not in the source" in checked.rejected[0]


@pytest.mark.parametrize(
    "text",
    [
        "The Grafana admin password on atlas is Sup3r-S3cret-Pass and more",
        "DB_PASSWORD=Sup3r-S3cret-Pass",
        "api key: Sup3r-S3cret-Pass",
        "postgres://admin:Sup3r-S3cret-Pass@atlas/db",
    ],
)
def test_secrets_are_redacted(text):
    assert "S3cret" not in validate.redact(text)


@pytest.mark.parametrize(
    "text", ["The password is stored in the vault.", "The secret is to restart it twice.", "Token usage is high."]
)
def test_ordinary_sentences_are_not_redacted(text):
    assert validate.redact(text) == text


@needs_db
def test_secrets_are_never_stored(writer):
    writer.ingest("The admin password on atlas is Sup3r-S3cret-Pass", Extraction())
    assert "S3cret" not in writer.prompts[0]
    assert writer.rows("SELECT count(*) FROM source WHERE owner = $1 AND text LIKE '%S3cret%'") == [(0,)]


@needs_db
def test_entities_nothing_refers_to_are_not_created(writer):
    unused = EntityOut(name="Ubuntu", kind="technology")
    writer.ingest("Tailscale IP 192.0.2.10", Extraction(entities=[ATLAS, unused], facts=[ip_fact("192.0.2.10")]))
    assert writer.rows("SELECT name FROM entity WHERE owner = $1") == [("atlas",)]


@needs_db
def test_a_guess_never_replaces_a_stated_fact(writer):
    writer.ingest("atlas uses Tailscale IP 192.0.2.10", Extraction(entities=[ATLAS], facts=[ip_fact("192.0.2.10")]))
    guess = ip_fact("192.0.2.20").model_copy(update={"basis": "inferred"})
    report = writer.ingest("Maybe Tailscale IP 192.0.2.20", Extraction(entities=[ATLAS], facts=[guess]), at=OCT_31)
    assert report.facts == {"ignored": 1}
    assert writer.facts("atlas") == [("atlas", "tailscale_ip", "192.0.2.10")]


def test_a_value_the_text_never_mentions_is_dropped():
    fact = FactOut(entity="atlas", attribute="os", value="unknown", statement="atlas os.", quote="atlas is up")
    checked = validate.check(Extraction(entities=[ATLAS], facts=[fact]), "atlas is up", {}, {}, {})
    assert checked.facts == []


@pytest.mark.parametrize(("quote", "kept"), [("Use tabs for indentation.", 1), ("Always use spaces.", 0)])
def test_an_instruction_must_quote_the_text(quote, kept):
    instruction = InstructionOut(slug="indent", text="Indent with tabs.", quote=quote)
    text = "Use tabs for indentation."
    checked = validate.check(Extraction(instructions=[instruction]), text, {}, {}, {})
    assert len(checked.instructions) == kept


@needs_db
def test_a_machine_address_given_to_software_is_asked_again(writer):
    writer.ingest("atlas uses Tailscale IP 192.0.2.10", Extraction(entities=[ATLAS], facts=[ip_fact("192.0.2.10")]))
    tailscale = EntityOut(name="Tailscale", kind="service")
    wrong = ip_fact("192.0.2.20").model_copy(update={"entity": "Tailscale"})
    answers = [
        Extraction(entities=[ATLAS, tailscale], facts=[wrong]),
        Extraction(entities=[ATLAS], facts=[ip_fact("192.0.2.20")]),
    ]

    async def call(prompt, model):
        if model is EndedFacts:
            return EndedFacts(), 50, 5
        writer.prompts.append(prompt)
        return answers.pop(0), 100, 20

    async def embed(_):
        return [1.0] + [0.0] * 383

    text = "I reinstalled Tailscale on atlas, its Tailscale IP 192.0.2.20"
    report = writer.run(upsert.ingest, text, reference_time=OCT_31, call=call, embed=embed)
    assert report.facts == {"superseded": 1}
    assert "belongs to the machine" in writer.prompts[-1]
    assert writer.facts("atlas") == [("atlas", "tailscale_ip", "192.0.2.20")]


def uses(value, text):
    return FactOut(entity="Ledger", attribute="uses", value=value, statement=text, quote=text)


@needs_db
def test_a_dropped_tool_stops_being_current(writer):
    ledger = EntityOut(name="Ledger", kind="project")
    writer.ingest("Ledger uses MongoDB", Extraction(entities=[ledger], facts=[uses("MongoDB", "Ledger uses MongoDB")]))
    text = "Ledger moved from MongoDB to Postgres"
    report = writer.ingest(
        text,
        Extraction(entities=[ledger], facts=[uses("Postgres", text)]),
        at=OCT_31,
        ends=["Ledger uses MongoDB"],
    )
    assert report.facts == {"inserted": 1, "ended": 1}
    assert writer.facts("Ledger") == [("Ledger", "uses", "Postgres")]


@needs_db
def test_an_older_source_does_not_end_a_newer_fact(writer):
    ledger = EntityOut(name="Ledger", kind="project")
    fact = uses("MongoDB", "Ledger uses MongoDB")
    writer.ingest("Ledger uses MongoDB", Extraction(entities=[ledger], facts=[fact]), at=OCT_31)
    writer.ingest("Ledger dropped MongoDB", Extraction(), at=OCT_16, ends=["Ledger uses MongoDB"])
    assert writer.facts("Ledger") == [("Ledger", "uses", "MongoDB")]


@needs_db
def test_a_relation_target_the_model_forgot_is_created(writer):
    ledger = EntityOut(name="Ledger", kind="project")
    writer.ingest("Ledger uses SQLite", Extraction(entities=[ledger], facts=[uses("SQLite", "Ledger uses SQLite")]))
    assert writer.facts("Ledger") == [("Ledger", "uses", "SQLite")]


@needs_db
def test_ending_a_fact_wins_over_repeating_it(writer):
    ledger = EntityOut(name="Ledger", kind="project")
    writer.ingest("Ledger uses MongoDB", Extraction(entities=[ledger], facts=[uses("MongoDB", "Ledger uses MongoDB")]))
    text = "Ledger moved off MongoDB"
    writer.ingest(
        text,
        Extraction(entities=[ledger], facts=[uses("MongoDB", text)]),
        at=OCT_31,
        ends=["Ledger uses MongoDB"],
    )
    assert writer.facts("Ledger") == []
