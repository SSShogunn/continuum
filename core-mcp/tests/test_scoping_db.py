import asyncio
import os
import uuid

import pytest

DB_URL = os.environ.get("CONTINUUM_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DB_URL, reason="CONTINUUM_TEST_DATABASE_URL not set")


@pytest.fixture(scope="module")
def loop():
    os.environ["CONTINUUM_DATABASE_URL"] = DB_URL or ""
    from app.infra import pg

    loop = asyncio.new_event_loop()
    loop.run_until_complete(pg.start())
    yield loop
    loop.run_until_complete(pg.stop())
    loop.close()


@pytest.fixture
def env(loop, monkeypatch):
    from app.memory import kg, memory, projects, prompt, search

    monkeypatch.setattr(kg, "schedule_extract", lambda *a: None)
    owner = f"test_{uuid.uuid4().hex[:12]}"

    def run(coro):
        return loop.run_until_complete(coro)

    yield type("Env", (), {"owner": owner, "run": staticmethod(run), "memory": memory, "projects": projects,
                           "prompt": prompt, "search": search, "kg": kg})
    run(memory.delete_account(owner))
    run(kg.delete_account(owner))


def seed(env):
    m, o, run = env.memory, env.owner, env.run
    run(m.save("editor-pref", "preference", "Editor choice", "The user writes code in Neovim with tmux.", owner=o, project=""))
    run(m.save("no-emojis", "rule", "Never use emojis", "Do not put emojis in code, commits or docs.", owner=o, project=""))
    run(m.save("shop-db", "fact", "Shop database", "The shop backend stores orders in PostgreSQL 16 with pgvector.", owner=o, project="shop"))
    run(m.save("shop-deploy", "howto", "Shop deploy", "Deploy the shop with docker compose on the freyr host.", owner=o, project="shop"))
    run(m.save("blog-db", "fact", "Blog database", "The blog stores posts in SQLite.", owner=o, project="blog"))
    run(m.save("blog-rule", "rule", "Blog rule", "In the blog repo always write British English.", owner=o, project="blog"))


def names(rows):
    return {r["name"] for r in rows}


def test_rule_category_lands_on_the_always_tier(env):
    seed(env)
    assert env.run(env.memory.get_entry("no-emojis", owner=env.owner))["recall"] == "always"
    assert env.run(env.memory.get_entry("shop-db", owner=env.owner))["recall"] == "relevance"


def test_search_scope_is_global_plus_project(env):
    seed(env)
    rows = env.run(env.memory.search("which database stores data", top_k=10, owner=env.owner, projects=["", "shop"]))
    assert "blog-db" not in names(rows)
    assert "shop-db" in names(rows)
    assert {r["project"] for r in rows} <= {"", "shop"}


def test_global_only_scope_never_returns_project_entries(env):
    seed(env)
    rows = env.run(env.memory.search("database", top_k=10, owner=env.owner, projects=[""]))
    assert all(r["project"] == "" for r in rows)


def test_exclude_scope_returns_only_other_projects(env):
    seed(env)
    rows = env.run(env.memory.search("database", top_k=10, owner=env.owner, exclude_projects=["", "shop"], lexical=False))
    assert names(rows) <= {"blog-db", "blog-rule"}


def test_directives_follow_the_scope(env):
    seed(env)
    in_shop = names(env.run(env.memory.list_directives(env.owner, projects=["", "shop"])))
    in_blog = names(env.run(env.memory.list_directives(env.owner, projects=["", "blog"])))
    assert in_shop == {"no-emojis"}
    assert in_blog == {"no-emojis", "blog-rule"}


def test_list_entries_filters_by_category_and_scope(env):
    seed(env)
    rows = env.run(env.memory.list_entries(category="fact", owner=env.owner, projects=["", "shop"]))
    assert names(rows) == {"shop-db"}
    assert names(env.run(env.memory.list_entries(owner=env.owner))) >= {"shop-db", "blog-db", "editor-pref"}


def test_names_are_unique_per_account_and_save_moves_projects(env):
    seed(env)
    env.run(env.memory.save("shop-db", "fact", "Shop database", "Moved.", owner=env.owner, project="blog"))
    entry = env.run(env.memory.get_entry("shop-db", owner=env.owner))
    assert entry["project"] == "blog" and entry["content"] == "Moved."
    assert env.run(env.memory.move("shop-db", "shop", owner=env.owner))
    assert env.run(env.memory.get_entry("shop-db", owner=env.owner))["project"] == "shop"


def test_hook_context_end_to_end(env):
    seed(env)
    result = env.run(env.prompt.build_hook_context(env.owner, "how do I deploy the shop with docker compose", project="shop"))
    assert result["context"].startswith("[Continuum memory — project: shop (+ global)]")
    assert "Never use emojis" in result["context"]
    assert "Blog rule" not in result["context"]
    assert "blog-db" not in result["context"]


def test_projects_resolve_by_remote_across_machines(env):
    p, o, run = env.projects, env.owner, env.run
    linux = run(p.resolve(o, "git@github.com:Someone/Shop.git", "/home/a/code/shop"))
    windows = run(p.resolve(o, "https://github.com/someone/shop", "D:\\work\\shop"))
    assert linux == windows == "shop"
    row = next(r for r in run(p.list_projects(o)) if r["project"] == "shop")
    assert row["remotes"] == ["github.com/someone/shop"]
    assert set(row["paths"]) == {"/home/a/code/shop", "d:/work/shop"}


def test_same_repo_name_different_remote_gets_its_own_project(env):
    p, o, run = env.projects, env.owner, env.run
    assert run(p.resolve(o, "git@github.com:alice/api.git", "/x/api")) == "api"
    assert run(p.resolve(o, "git@github.com:bob/api.git", "/y/api")) == "api-2"
    assert run(p.resolve(o, "git@github.com:alice/api.git", None)) == "api"


def test_repo_without_remote_resolves_by_path(env):
    p, o, run = env.projects, env.owner, env.run
    assert run(p.resolve(o, None, "/home/a/scratch/notes")) == "notes"
    assert run(p.resolve(o, None, "/home/a/scratch/notes/")) == "notes"


def test_no_remote_and_no_root_is_global(env):
    assert env.run(env.projects.resolve(env.owner, None, None)) == ""


def test_existing_migrated_project_adopts_the_first_remote(env):
    p, o, run = env.projects, env.owner, env.run
    run(p.ensure(o, "continuum"))
    assert run(p.resolve(o, "git@github.com:SSShogunn/continuum.git", "/home/a/continuum")) == "continuum"
    assert len(run(p.list_projects(o))) == 1


def test_concurrent_resolution_creates_one_project(env):
    p, o, run = env.projects, env.owner, env.run

    async def many():
        return await asyncio.gather(*(p.resolve(o, "git@github.com:z/race.git", "/r/race") for _ in range(8)))

    assert set(run(many())) == {"race"}
    assert [r["project"] for r in run(p.list_projects(o))] == ["race"]


def test_deleting_a_project_removes_its_memories_only(env):
    seed(env)
    env.run(env.projects.ensure(env.owner, "blog"))
    assert env.run(env.projects.delete(env.owner, "blog")) == 2
    left = names(env.run(env.memory.list_entries(owner=env.owner)))
    assert "blog-db" not in left and {"shop-db", "editor-pref"} <= left


def test_fact_contradictions_stay_inside_their_project(env, monkeypatch):
    from datetime import datetime, timezone

    from app.infra import pg
    from app.memory import edges

    seed(env)
    o, run = env.owner, env.run
    now = datetime.now(timezone.utc)
    emb = run(env.search.embed("orders are stored in PostgreSQL"))

    async def setup():
        async with pg.pool().acquire() as conn:
            app_id = await conn.fetchval(
                "INSERT INTO entity_node (owner, name, name_norm, type, created_at, updated_at) "
                "VALUES ($1, 'app', 'app', 'project', $2, $2) RETURNING id", o, now)
            db_id = await conn.fetchval(
                "INSERT INTO entity_node (owner, name, name_norm, type, created_at, updated_at) "
                "VALUES ($1, 'database', 'database', 'technology', $2, $2) RETURNING id", o, now)
            for episode, fact in (("blog-db", "app stores data in SQLite"), ("shop-db", "app stores data in PostgreSQL")):
                await conn.execute(
                    "INSERT INTO entity_edge (owner, source_id, target_id, predicate, fact, fact_embedding, "
                    "episode_name, valid_at, created_at) VALUES ($1, $2, $3, 'USES', $4, $5, $6, $7, $7)",
                    o, app_id, db_id, fact, emb, episode, now)
            return app_id, db_id

    app_id, db_id = run(setup())
    prompts = []

    async def structured(prompt_text, model):
        prompts.append(prompt_text)
        return edges.EdgeResolutions(resolutions=[])

    monkeypatch.setattr(edges, "structured", structured)
    new = edges.NewEdge(app_id, db_id, "USES", "app stores data in MySQL", emb, now, None)

    async def resolve():
        async with pg.pool().acquire() as conn:
            return await edges.resolve_edges(conn, o, "shop-deploy", [new], now, "shop")

    run(resolve())
    assert "PostgreSQL" in prompts[0] and "SQLite" not in prompts[0]

    facts = run(env.search.fact_search(o, "where does the app store data", projects=["", "blog"]))
    assert {f["fact"] for f in facts} == {"app stores data in SQLite"}
    graph = run(env.kg.graph(o, ["", "shop"]))
    assert {e["project"] for e in graph["edges"]} == {"shop"}
