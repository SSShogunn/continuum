"""Hook context assembly: project scoping, session dedup, per-item floor, ranking.

Postgres, Redis and the embedding model are replaced with in-memory fakes; the
code under test is the assembly logic in app.memory.prompt.
"""

import asyncio

import pytest

from app.memory import hook_session, prompt


class FakeRedis:
    def __init__(self):
        self.kv, self.sets = {}, {}

    async def get(self, key):
        return self.kv.get(key)

    async def set(self, key, value, ex=None):
        self.kv[key] = value.encode()

    async def delete(self, *keys):
        for k in keys:
            self.kv.pop(k, None)
            self.sets.pop(k, None)

    async def smismember(self, key, members):
        return [m in self.sets.get(key, set()) for m in members]

    async def sadd(self, key, *members):
        self.sets.setdefault(key, set()).update(members)

    async def expire(self, key, ttl):
        pass


def entry(name, score, project="", similarity=0.9, description="d"):
    return {"name": name, "category": "fact", "project": project, "recall": "relevance",
            "description": description, "content": "", "score": score, "similarity": similarity,
            "updated_at": "2026-01-01"}


def fact(text, score, project="", similarity=0.9):
    return {"source": "a", "predicate": "IS", "target": "b", "fact": text, "episode_name": "e",
            "project": project, "score": score, "similarity": similarity}


def in_scope(item, projects, exclude, min_similarity, lexical):
    if projects is not None and item["project"] not in projects:
        return False
    if exclude and item["project"] in exclude:
        return False
    if not lexical and min_similarity is not None and item["similarity"] < min_similarity:
        return False
    return True


@pytest.fixture
def store(monkeypatch):
    data = {
        "directives": [
            {"name": "no-emojis", "category": "rule", "project": "", "description": "Never use emojis", "content": "No emojis."},
            {"name": "other-rule", "category": "rule", "project": "other", "description": "Only for other", "content": "x"},
        ],
        "entries": [entry("proj-arch", 0.02, "proj"), entry("user-role", 0.03), entry("other-notes", 0.04, "other", 0.7)],
        "facts": [fact("api uses fastapi", 0.02, "proj"), fact("api uses fastapi", 0.01)],
        "tops": (0.70, 0.80),
        "calls": [],
        "embeds": 0,
    }

    async def embed(text):
        data["embeds"] += 1
        return [0.0]

    async def list_directives(owner, projects=None):
        return [d for d in data["directives"] if projects is None or d["project"] in projects]

    async def top_similarity(owner, emb, projects=None):
        data["calls"].append(("top", projects))
        return data["tops"]

    async def msearch(query, top_k=5, owner="", recall_in=None, projects=None, exclude_projects=None,
                      min_similarity=None, lexical=True, **kw):
        data["calls"].append(("memory", projects, exclude_projects, min_similarity, lexical, kw.get("query_embedding")))
        hits = [e for e in data["entries"] if in_scope(e, projects, exclude_projects, min_similarity, lexical)]
        return sorted(hits, key=lambda e: e["score"], reverse=True)[:top_k]

    async def fsearch(owner, query, top_k=5, projects=None, exclude_projects=None, min_similarity=None,
                      lexical=True, **kw):
        data["calls"].append(("fact", projects, exclude_projects, min_similarity, lexical, kw.get("query_embedding")))
        return [f for f in data["facts"] if in_scope(f, projects, exclude_projects, min_similarity, lexical)][:top_k]

    async def list_by_names(names, owner="", projects=None):
        return []

    monkeypatch.setattr(prompt, "embed", embed)
    monkeypatch.setattr(prompt.memory, "list_directives", list_directives)
    monkeypatch.setattr(prompt.memory, "search", msearch)
    monkeypatch.setattr(prompt.memory, "list_by_names", list_by_names)
    monkeypatch.setattr(prompt.search, "top_similarity", top_similarity)
    monkeypatch.setattr(prompt.search, "fact_search", fsearch)
    return data


def run(coro):
    return asyncio.run(coro)


def build(session=None, query="how is the proj api structured", project="proj"):
    return run(prompt.build_hook_context("u", query, project=project, session=session))


def calls(store, kind, scoped=True):
    return [c for c in store["calls"] if c[0] == kind and (c[1] is not None) == scoped]


def test_scope_is_global_plus_current_project(store):
    build()
    assert store["calls"][0] == ("top", ["", "proj"])
    assert all(c[1] == ["", "proj"] for c in calls(store, "memory") + calls(store, "fact"))


def test_other_projects_only_through_the_strict_cross_project_search(store):
    build()
    cross = calls(store, "memory", scoped=False)
    assert len(cross) == 1
    _, projects, exclude, floor, lexical, _ = cross[0]
    assert exclude == ["", "proj"] and floor == prompt.HOOK_CROSS_PROJECT_FLOOR and lexical is False


def test_weak_match_from_another_project_is_left_out(store):
    result = build()
    assert "other-notes" not in result["memories"]


def test_strong_match_from_another_project_is_labelled(store):
    store["entries"][2]["similarity"] = 0.9
    result = build()
    assert "other-notes" in result["memories"]
    assert "other-notes [fact]: d (from project other)" in result["context"]


def test_rules_of_other_projects_are_not_injected(store):
    result = build()
    assert "Never use emojis" in result["context"]
    assert "Only for other" not in result["context"]


def test_no_project_means_global_only(store):
    result = build(project="")
    assert store["calls"][0] == ("top", [""])
    assert all(c[1] == [""] for c in calls(store, "memory") + calls(store, "fact"))
    assert "user-role [fact]: d\n" in result["context"]
    assert "proj-arch [fact]: d (from project proj)" in result["context"]
    assert "global only" in result["context"]


def test_header_names_the_project(store):
    assert build()["context"].startswith("[Continuum memory — project: proj (+ global)]")


def test_legacy_hook_without_session_gets_everything_every_time(store):
    for _ in range(2):
        result = build()
        assert "Never use emojis" in result["context"]
        assert result["memories"] == ["user-role", "proj-arch"]


def test_query_is_embedded_once_and_reused(store):
    build()
    assert store["embeds"] == 1
    assert all(c[5] == [0.0] for c in store["calls"] if c[0] != "top")


def test_floors_sit_a_margin_below_the_best_match(store):
    build()
    assert calls(store, "memory")[0][3] == pytest.approx(0.70 - prompt.HOOK_ITEM_MARGIN)
    assert calls(store, "fact")[0][3] == pytest.approx(0.80 - prompt.HOOK_ITEM_MARGIN)


def test_floor_never_drops_below_the_absolute_minimum(store):
    store["tops"] = (0.50, 0.73)
    build()
    assert calls(store, "memory")[0][3] == prompt.HOOK_ITEM_FLOOR


def test_below_the_gate_nothing_in_scope_is_searched(store):
    store["tops"] = (0.6, 0.65)
    result = build()
    assert calls(store, "memory") == [] and calls(store, "fact") == []
    assert result["memories"] == [] and result["gate_passed"] is False


def test_results_are_ranked_and_deduped(store):
    result = build()
    assert result["memories"] == ["user-role", "proj-arch"]
    assert result["facts"] == 1
    assert result["context"].count("api uses fastapi") == 1


def test_session_sends_rules_and_items_once(store):
    session = hook_session.HookSession(FakeRedis(), "u", "sess-1")
    first = build(session)
    assert "Never use emojis" in first["context"] and first["memories"]

    second = build(session)
    assert second["context"] is None
    assert second["skipped_seen"] == 3 and second["directives"] == []


def test_new_match_later_in_session_is_still_sent(store):
    session = hook_session.HookSession(FakeRedis(), "u", "sess-1")
    build(session)
    store["entries"].append(entry("deploy-notes", 0.05, "proj"))
    result = build(session)
    assert result["memories"] == ["deploy-notes"]
    assert "Never use emojis" not in result["context"]


def test_changed_rules_are_resent_marked_updated(store):
    session = hook_session.HookSession(FakeRedis(), "u", "sess-1")
    build(session)
    store["directives"][0]["content"] = "No emojis, ever."
    result = build(session)
    assert "Standing rules (updated this session)" in result["context"]


def test_session_start_resets_what_was_seen(store):
    session = hook_session.HookSession(FakeRedis(), "u", "sess-1")
    build(session)
    start = run(prompt.build_session_start_context("u", project="proj", session=session))
    assert "Never use emojis" in start["context"] and "Only for other" not in start["context"]
    after = build(session)
    assert after["memories"] == ["user-role", "proj-arch"]
    assert "Never use emojis" not in after["context"]


def test_irrelevant_message_injects_nothing_once_rules_delivered(store):
    store["tops"] = (0.6, 0.65)
    session = hook_session.HookSession(FakeRedis(), "u", "sess-1")
    run(prompt.build_session_start_context("u", project="proj", session=session))
    assert build(session, query="thanks")["context"] is None


def test_redis_failure_degrades_to_sending(store):
    class Broken(FakeRedis):
        async def smismember(self, key, members):
            raise ConnectionError("down")

        async def get(self, key):
            raise ConnectionError("down")

    result = build(hook_session.HookSession(Broken(), "u", "sess-1"))
    assert result["memories"] and "Never use emojis" in result["context"]
