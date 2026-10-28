import re

from ..infra import pg

GLOBAL = ""
_SLUG_CHARS = re.compile(r"[^a-z0-9]+")
_SCP_REMOTE = re.compile(r"^(?:[\w.-]+@)?([\w.-]+):(?!//)(.+)$")


def slugify(value: str) -> str:
    return _SLUG_CHARS.sub("-", (value or "").lower()).strip("-")[:64]


GLOBAL_ALIASES = frozenset({"global", "default", "none", "-"})


def project_slug(value: str | None) -> str:
    raw = (value or "").strip().lower()
    return GLOBAL if raw in GLOBAL_ALIASES else slugify(raw)


def normalize_remote(url: str | None) -> str:
    url = (url or "").strip()
    if not url:
        return ""
    scp = _SCP_REMOTE.match(url)
    if scp and "://" not in url:
        host, path = scp.groups()
    else:
        url = re.sub(r"^[a-z+]+://", "", url, flags=re.IGNORECASE)
        url = url.split("@", 1)[-1]
        host, _, path = url.partition("/")
        host = host.split(":", 1)[0]
    path = re.sub(r"\.git/?$", "", path.strip("/"))
    if not host or not path:
        return ""
    return f"{host.lower()}/{path.lower()}"


def normalize_path(path: str | None) -> str:
    path = (path or "").strip().replace("\\", "/").rstrip("/")
    if re.match(r"^[A-Za-z]:", path):
        path = path.lower()
    return path


def _repo_name(remote: str, path: str) -> str:
    if remote:
        return remote.rsplit("/", 1)[-1]
    return path.rsplit("/", 1)[-1] if path else ""


async def resolve(owner: str, remote: str | None = None, root: str | None = None) -> str:
    remote, root = normalize_remote(remote), normalize_path(root)
    if not owner or not (remote or root):
        return GLOBAL
    async with pg.pool().acquire() as conn:
        async with conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock(hashtext($1))", owner)
            slug = None
            if remote:
                slug = await conn.fetchval(
                    "SELECT slug FROM project WHERE owner = $1 AND $2 = ANY(remotes) ORDER BY created_at LIMIT 1",
                    owner, remote,
                )
            if slug is None and root:
                slug = await conn.fetchval(
                    "SELECT slug FROM project WHERE owner = $1 AND $2 = ANY(paths) ORDER BY created_at LIMIT 1",
                    owner, root,
                )
            if slug is None:
                base = slugify(_repo_name(remote, root))
                if not base:
                    return GLOBAL
                slug = await conn.fetchval(
                    "SELECT slug FROM project WHERE owner = $1 AND slug = $2 AND remotes = '{}'",
                    owner, base,
                )
                if slug is None:
                    taken = set(await conn.fetchval(
                        "SELECT coalesce(array_agg(slug), '{}') FROM project WHERE owner = $1", owner
                    ))
                    slug, n = base, 2
                    while slug in taken:
                        slug, n = f"{base}-{n}", n + 1
                    await conn.execute(
                        "INSERT INTO project (owner, slug) VALUES ($1, $2)", owner, slug
                    )
            await conn.execute(
                """
                UPDATE project SET
                    remotes = CASE WHEN $3 = '' OR $3 = ANY(remotes) THEN remotes ELSE remotes || $3 END,
                    paths = CASE WHEN $4 = '' OR $4 = ANY(paths) THEN paths ELSE paths || $4 END
                WHERE owner = $1 AND slug = $2
                """,
                owner, slug, remote, root,
            )
    return slug


async def ensure(owner: str, project: str) -> str:
    slug = project_slug(project)
    if slug:
        async with pg.pool().acquire() as conn:
            await conn.execute(
                "INSERT INTO project (owner, slug) VALUES ($1, $2) ON CONFLICT DO NOTHING", owner, slug
            )
    return slug


async def list_projects(owner: str) -> list[dict]:
    async with pg.pool().acquire() as conn:
        rows = await conn.fetch(
            """
            SELECT p.slug, p.remotes, p.paths, count(m.name) AS memories
            FROM project p
            LEFT JOIN memory m ON m.owner = p.owner AND m.project = p.slug AND m.archived_at IS NULL
            WHERE p.owner = $1
            GROUP BY p.slug, p.remotes, p.paths
            ORDER BY count(m.name) DESC, p.slug
            """,
            owner,
        )
    return [
        {"project": r["slug"], "remotes": list(r["remotes"]), "paths": list(r["paths"]), "memories": r["memories"]}
        for r in rows
    ]


async def delete(owner: str, project: str) -> int:
    async with pg.pool().acquire() as conn:
        async with conn.transaction():
            result = await conn.execute(
                "DELETE FROM memory WHERE owner = $1 AND project = $2", owner, project
            )
            await conn.execute("DELETE FROM project WHERE owner = $1 AND slug = $2", owner, project)
    return int(result.split()[-1])
