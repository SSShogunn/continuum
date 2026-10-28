"""Storing: unchanged saves, capture scoping and merge planning, categories, projects."""

import asyncio
from datetime import datetime, timezone

import pytest

from app.memory import capture, memory, projects, search, taxonomy


def test_above_floor_keeps_only_close_semantic_hits():
    rows = [{"similarity": 0.8}, {"similarity": 0.44}, {"similarity": None}]
    assert search.above_floor(rows, 0.45) == [{"similarity": 0.8}]
    assert search.above_floor(rows, None) == rows


def test_scope_filter_builds_include_and_exclude_clauses():
    params = ["owner"]
    clause = search.scope_filter(params, ["", "proj"], ["x"], column="m.project")
    assert clause == " AND m.project = ANY($2::text[]) AND NOT (m.project = ANY($3::text[]))"
    assert params == ["owner", ["", "proj"], ["x"]]
    assert search.scope_filter([], None) == ""


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("memory-save-selectivity [preference]", "memory-save-selectivity"),
        ("chat-quality-drop [project] [project]", "chat-quality-drop"),
        ("  plain-name  ", "plain-name"),
        ("[only-a-tag]", "[only-a-tag]"),
        ("uses [brackets] mid-name", "uses [brackets] mid-name"),
    ],
)
def test_clean_name_strips_trailing_type_tags(raw, expected):
    assert memory.clean_name(raw) == expected


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("git@github.com:SSShogunn/continuum.git", "github.com/ssshogunn/continuum"),
        ("https://github.com/SSShogunn/continuum", "github.com/ssshogunn/continuum"),
        ("https://user:tok@github.com/SSShogunn/continuum.git/", "github.com/ssshogunn/continuum"),
        ("ssh://git@gitlab.example.com:2222/team/app.git", "gitlab.example.com/team/app"),
        ("", ""),
        ("not a remote", ""),
    ],
)
def test_normalize_remote(raw, expected):
    assert projects.normalize_remote(raw) == expected


def test_normalize_path_handles_windows_and_trailing_slashes():
    assert projects.normalize_path("D:\\VSCode\\Stardust\\") == "d:/vscode/stardust"
    assert projects.normalize_path("/home/aman/Projects/continuum/") == "/home/aman/Projects/continuum"


def test_slugify():
    assert projects.slugify("My Repo_v2") == "my-repo-v2"
    assert projects.slugify("---") == ""


@pytest.mark.parametrize(
    "raw,expected",
    [("guideline", "rule"), ("Preference", "preference"), ("user", "person"), ("project", "fact"),
     ("how-to", "howto"), ("whatever", "fact"), (None, "fact")],
)
def test_normalize_category(raw, expected):
    assert taxonomy.normalize_category(raw) == expected


def test_rule_category_defaults_to_always_but_explicit_tier_wins():
    assert taxonomy.normalize_recall(None, "rule") == "always"
    assert taxonomy.normalize_recall("relevance", "rule") == "relevance"
    assert taxonomy.normalize_recall(None, "fact") == "relevance"


def test_new_lines_ignores_bullets_case_and_spacing():
    existing = "- Uses FastAPI\n- deploys  via docker"
    assert capture.new_lines(existing, "* uses fastapi\n- Deploys via Docker\n- Redis 7 for queues") == "- Redis 7 for queues"


@pytest.mark.parametrize(
    "existing,content,shown,expected",
    [
        (None, "new", False, ("save", "new")),
        ({"content": "a\nb\nc"}, "a\nb\nc\nd", True, ("save", "a\nb\nc\nd")),
        ({"content": "line one\nline two\nline three"}, "line four", True, ("append", "line four")),
        ({"content": "a\nb"}, "a\nb\nc", False, ("append", "c")),
        ({"content": "a\nb"}, "- a", False, ("skip", "")),
    ],
)
def test_plan_write(existing, content, shown, expected):
    assert capture.plan_write(existing, content, shown) == expected


def test_identical_save_skips_embedding_and_graph(monkeypatch):
    now = datetime.now(timezone.utc)

    async def get_entry(name, owner=""):
        return {"name": name, "category": "fact", "project": "proj", "recall": "relevance", "description": "d",
                "content": "c", "updated_at": now, "archived_at": None}

    async def embed(text):
        raise AssertionError("unchanged save must not re-embed")

    monkeypatch.setattr(memory, "get_entry", get_entry)
    monkeypatch.setattr(memory, "embed", embed)
    monkeypatch.setattr(memory.kg, "schedule_extract", lambda *a: (_ for _ in ()).throw(AssertionError("no extract")))
    record = asyncio.run(memory.save("n", "fact", "d", "c", owner="u", project="proj"))
    assert record["unchanged"] is True


def test_moving_projects_is_not_an_identical_save(monkeypatch):
    now = datetime.now(timezone.utc)

    async def get_entry(name, owner=""):
        return {"name": name, "category": "fact", "project": "proj", "recall": "relevance", "description": "d",
                "content": "c", "updated_at": now, "archived_at": None}

    async def embed(text):
        raise RuntimeError("reached the write path")

    monkeypatch.setattr(memory, "get_entry", get_entry)
    monkeypatch.setattr(memory, "embed", embed)
    with pytest.raises(RuntimeError, match="write path"):
        asyncio.run(memory.save("n", "fact", "d", "c", owner="u", project=""))


class CaptureStore:
    def __init__(self):
        self.entries = {}
        self.saved, self.appended, self.near_scopes = [], [], []
        self.near = None


@pytest.fixture
def cap(monkeypatch):
    store = CaptureStore()

    async def get_entry(name, owner=""):
        return store.entries.get(name)

    async def nearest(owner, emb, projects=None):
        store.near_scopes.append(projects)
        return store.near

    async def append(name, text, owner=""):
        store.appended.append((name, text))

    async def save(name, category, description, content, owner="", project="", recall=None, supersedes=None):
        store.saved.append({"name": name, "category": category, "project": project, "recall": recall, "content": content})
        return {"name": name}

    async def embed(text):
        return [0.0]

    monkeypatch.setattr(capture.memory, "get_entry", get_entry)
    monkeypatch.setattr(capture.memory, "nearest", nearest)
    monkeypatch.setattr(capture.memory, "append", append)
    monkeypatch.setattr(capture.memory, "save", save)
    monkeypatch.setattr(capture, "embed", embed)
    return store


def cand(name, content, scope="project", category="fact"):
    return capture.Candidate(name=name, scope=scope, category=category, description="d", content=content)


def write(c, target="proj", in_scope=("", "proj")):
    return asyncio.run(capture._write_candidate(c, c.name, c.content, "u", target, list(in_scope), shown={}))


def test_existing_global_entry_is_updated_in_place(cap):
    cap.entries["editor"] = {"content": "uses vim", "project": "", "recall": "relevance"}
    write(cand("editor", "uses vim\nuses tmux", scope="global"), target="")
    assert cap.appended == [("editor", "uses tmux")] and cap.saved == []


def test_near_duplicate_is_looked_up_across_global_and_project(cap):
    cap.entries["deploy-setup"] = {"content": "docker compose on freyr", "project": "proj", "recall": "relevance"}
    cap.near = ("deploy-setup", 0.86)
    write(cand("deployment", "docker compose on freyr\ncaddy in front"))
    assert cap.near_scopes == [["", "proj"]]
    assert cap.appended == [("deploy-setup", "caddy in front")]


def test_distinct_new_entry_is_saved_to_its_target_project(cap):
    cap.near = ("something-else", 0.5)
    write(cand("new-thing", "fact"))
    assert cap.saved == [{"name": "new-thing", "category": "fact", "project": "proj", "recall": "relevance", "content": "fact"}]


def test_capture_never_creates_an_always_on_rule(cap):
    write(cand("no-emojis", "never use emojis", scope="global", category="rule"), target="")
    assert cap.saved[0]["category"] == "rule" and cap.saved[0]["recall"] == "relevance"


def test_updating_an_always_on_rule_keeps_its_tier(cap):
    cap.entries["no-emojis"] = {"content": "never use emojis", "project": "", "recall": "always"}
    capture_shown = {"no-emojis": {}}
    asyncio.run(capture._write_candidate(cand("no-emojis", "never use emojis in code or docs", "global", "rule"),
                                         "no-emojis", "never use emojis in code or docs", "u", "", ["", "proj"],
                                         shown=capture_shown))
    assert cap.saved[0]["recall"] == "always" and cap.saved[0]["project"] == ""


def test_name_taken_by_another_project_is_not_overwritten(cap):
    cap.entries["deploy"] = {"content": "other project's deploy", "project": "other", "recall": "relevance"}
    write(cand("deploy", "this project's deploy"))
    assert cap.saved[0]["name"] == "deploy-proj" and cap.saved[0]["project"] == "proj"
    assert cap.appended == []


@pytest.fixture
def extraction(cap, monkeypatch):
    async def search(*a, **kw):
        return []

    async def list_entries(**kw):
        return []

    monkeypatch.setattr(capture.memory, "search", search)
    monkeypatch.setattr(capture.memory, "list_entries", list_entries)
    seen = {}

    def use(candidates):
        async def structured(prompt, model):
            seen["prompt"] = prompt
            return capture.CandidateList(candidates=candidates)
        monkeypatch.setattr(capture.llm, "structured", structured)
        return seen

    return use


def test_project_facts_are_dropped_when_no_project_was_detected(cap, extraction):
    seen = extraction([cand("repo-arch", "fastapi + postgres"), cand("editor", "uses vim", scope="global")])
    written = asyncio.run(capture.extract_candidates("u", "s", "a long transcript", project=""))
    assert written == 1
    assert [s["name"] for s in cap.saved] == ["editor"] and cap.saved[0]["project"] == ""
    assert 'return only "global" candidates' in seen["prompt"]


def test_scope_routes_each_candidate(cap, extraction):
    extraction([cand("repo-arch", "fastapi + postgres"), cand("editor", "uses vim", scope="global")])
    asyncio.run(capture.extract_candidates("u", "s", "a long transcript", project="proj"))
    assert {s["name"]: s["project"] for s in cap.saved} == {"repo-arch": "proj", "editor": ""}


@pytest.mark.parametrize("raw,expected", [("global", ""), ("GLOBAL", ""), ("", ""), (None, ""), ("default", ""),
                                          ("-", ""), ("Continuum", "continuum"), ("my repo", "my-repo")])
def test_project_slug_accepts_global_aliases(raw, expected):
    assert projects.project_slug(raw) == expected


def test_repo_named_global_still_gets_its_own_project():
    assert projects.slugify("global") == "global"
