"""Storing: unchanged saves, categories, projects."""

import asyncio
from datetime import datetime, timezone

import pytest

from app.memory import memory, projects, search, taxonomy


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
    assert projects.normalize_path("D:\\VSCode\\Webshop\\") == "d:/vscode/webshop"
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


@pytest.mark.parametrize("raw,expected", [("global", ""), ("GLOBAL", ""), ("", ""), (None, ""), ("default", ""),
                                          ("-", ""), ("Continuum", "continuum"), ("my repo", "my-repo")])
def test_project_slug_accepts_global_aliases(raw, expected):
    assert projects.project_slug(raw) == expected


def test_repo_named_global_still_gets_its_own_project():
    assert projects.slugify("global") == "global"
