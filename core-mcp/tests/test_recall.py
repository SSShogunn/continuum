import asyncio
import os
import uuid
from datetime import datetime, timezone

import pytest

from app.infra import pg
from app.memory import hook, store
from app.memory.recall import HOOK, TOOL, recall

DB_URL = os.environ.get("CONTINUUM_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DB_URL, reason="CONTINUUM_TEST_DATABASE_URL not set")

NOW = datetime(2026, 10, 1, tzinfo=timezone.utc)
NEAR = [1.0] + [0.0] * 383
FAR = [0.0, 1.0] + [0.0] * 382


async def embed_far(_):
    return FAR


async def embed_near(_):
    return NEAR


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

    def entity(self, name, kind="machine", project="", card=None):
        return self.run(store.ensure_entity, name, kind, project=project, card_embedding=card)

    def fact(self, entity_id, attribute, value, at=NOW, basis="stated"):
        self.run(store.seed_attributes)
        shape = self.run(store.ensure_attribute, attribute, "entity" if isinstance(value, int) else "text")
        self.run(
            store.put_fact, entity_id, shape, statement="s", quote="q", valid_from=at, basis=basis,
            value_text=None if isinstance(value, int) else value,
            value_entity_id=value if isinstance(value, int) else None,
        )

    def recall(self, query, embed=embed_far, **kwargs):
        return self.run(recall, query, embed=embed, **kwargs)

    def values(self, query, **kwargs):
        return [(f["entity"], f["attribute"], f["value"]) for f in self.recall(query, **kwargs).facts]


@pytest.fixture
def memory(loop):
    memory = Memory(loop, f"test_{uuid.uuid4().hex[:12]}")
    yield memory
    memory.run(store.delete_owner)


def test_nothing_comes_back_when_no_entity_is_named(memory):
    memory.fact(memory.entity("atlas", card=NEAR), "os", "Ubuntu")
    assert memory.recall("thanks, that worked").facts == []


def test_a_named_entity_brings_its_current_facts_only(memory):
    atlas = memory.entity("atlas")
    memory.fact(atlas, "tailscale_ip", "192.0.2.10")
    memory.fact(atlas, "tailscale_ip", "192.0.2.20", at=datetime(2026, 11, 1, tzinfo=timezone.utc))
    assert memory.values("what is atlas's address?") == [("atlas", "tailscale_ip", "192.0.2.20")]


def test_the_hook_leaves_out_guesses(memory):
    atlas = memory.entity("atlas")
    memory.fact(atlas, "os", "Ubuntu", basis="inferred")
    assert memory.values("tell me about atlas", limits=HOOK) == []
    assert memory.values("tell me about atlas", limits=TOOL) == [("atlas", "os", "Ubuntu")]


def test_links_between_named_entities_come_first(memory):
    atlas = memory.entity("atlas")
    caddy = memory.entity("Caddy", kind="service")
    memory.fact(atlas, "os", "Ubuntu")
    memory.fact(caddy, "runs_on", atlas)
    assert memory.values("is Caddy set up on atlas?")[0] == ("Caddy", "runs_on", "atlas")


def test_another_projects_entities_stay_hidden(memory):
    memory.fact(memory.entity("Worker", kind="service", project="webshop"), "port", "9000")
    assert memory.values("restart the Worker", project="ledger") == []
    assert memory.values("restart the Worker", project="webshop") != []


def test_recent_turns_and_close_cards_are_fallbacks(memory):
    memory.fact(memory.entity("atlas", card=NEAR), "os", "Ubuntu")
    assert memory.values("what about its os?", recent="user: check atlas") != []
    assert memory.values("the home server", embed=embed_near) != []


def test_already_shown_facts_are_not_repeated(memory):
    memory.fact(memory.entity("atlas"), "os", "Ubuntu")
    first = memory.run(hook.prompt, "", "atlas", embed=embed_far)
    assert "os = Ubuntu" in first["context"]
    again = memory.run(hook.prompt, "", "atlas", embed=embed_far, exclude=frozenset(first["shown"]))
    assert again["context"] is None


def test_instructions_are_sent_at_start_and_again_only_when_they_change(memory):
    memory.run(store.put_instruction, "shell", "Use fish.")
    start = memory.run(hook.session_start, "")
    assert "Use fish." in start["context"]
    same = memory.run(hook.prompt, "", "hello", embed=embed_far, digest=start["digest"])
    assert same["context"] is None
    memory.run(store.put_instruction, "shell", "Use zsh.")
    changed = memory.run(hook.prompt, "", "hello", embed=embed_far, digest=start["digest"])
    assert "Use zsh." in changed["context"]


def test_a_hook_ping_is_remembered(memory):
    assert not memory.run(store.hook_seen, 60)
    memory.run(store.record_hook_ping)
    assert memory.run(store.hook_seen, 60)
    memory.run(lambda conn, owner: conn.execute("DELETE FROM account_settings WHERE clerk_id = $1", owner))
