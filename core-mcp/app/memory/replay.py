import argparse
import asyncio
from typing import NamedTuple

from ..infra import pg
from . import jobs, store, validate

HELD_WORDS = ("password", "passwd", "passphrase")


class Plan(NamedTuple):
    instructions: list
    extract: list
    held: list


async def plan(
    conn, owner: str, projects: list[str], skip: list[str],
    *, all_projects: bool = False, skip_projects: list[str] = (), standing_only: bool = False,
) -> Plan:
    rows = await conn.fetch(
        "SELECT name, project, recall, content, updated_at FROM memory "
        "WHERE owner = $1 AND archived_at IS NULL "
        "AND ($2 OR project = ANY($3::text[])) AND NOT project = ANY($4::text[]) "
        "AND NOT name = ANY($5::text[]) AND (NOT $6 OR recall = 'always') "
        "ORDER BY updated_at, name",
        owner, all_projects, ["", *projects], list(skip_projects), skip, standing_only,
    )
    result = Plan([], [], [])
    for row in rows:
        text = validate.redact(row["content"]).strip()
        if any(word in text.casefold() for word in HELD_WORDS):
            result.held.append(row)
        elif row["recall"] == "always" and 0 < len(text) <= validate.MAX_INSTRUCTION:
            result.instructions.append(row)
        elif text:
            result.extract.append(row)
    return result


async def apply(conn, owner: str, planned: Plan) -> int:
    queued = 0
    async with conn.transaction():
        for row in planned.instructions:
            text = validate.redact(row["content"]).strip()
            await store.put_instruction(conn, owner, row["name"], text, row["project"])
        for row in planned.extract:
            for part in jobs.chunks(validate.redact(row["content"])):
                await jobs.enqueue_text(
                    conn, owner, part, source_kind="replay", job_kind="replay",
                    project=row["project"], reference_time=row["updated_at"],
                )
                queued += 1
    return queued


def describe(planned: Plan) -> str:
    sections = (
        ("Kept word for word as instructions, no model call", planned.instructions),
        ("Sent to the model", planned.extract),
        ("Held back because they mention a password; review and save by hand", planned.held),
    )
    lines = []
    for title, rows in sections:
        lines.append(f"{title}: {len(rows)}")
        lines += [f"  {row['name']} ({row['project'] or 'global'})" for row in rows]
    characters = sum(len(row["content"]) for row in planned.extract)
    lines.append(f"Characters to send: {characters}")
    return "\n".join(lines)


async def run(args) -> None:
    await pg.start()
    try:
        async with pg.pool().acquire() as conn:
            planned = await plan(
                conn, args.owner, args.project, args.skip,
                all_projects=args.all_projects, skip_projects=args.skip_project, standing_only=args.standing_only,
            )
            print(describe(planned))
            if not args.apply:
                print("Dry run. Nothing was written. Add --apply to do it.")
                return
            queued = await apply(conn, args.owner, planned)
            print(f"Queued {queued} job(s). The server works through them.")
    finally:
        await pg.stop()


def main() -> None:
    parser = argparse.ArgumentParser(description="Copy memories from the old memory table into the new memory.")
    parser.add_argument("--owner", default="", help="account whose memories to replay")
    parser.add_argument("--project", action="append", default=[], help="project to include besides global; repeatable")
    parser.add_argument("--all-projects", action="store_true", help="include every project, not only the named ones")
    parser.add_argument("--skip-project", action="append", default=[], help="project to leave out; repeatable")
    parser.add_argument("--standing-only", action="store_true", help="only memories marked to be injected every time")
    parser.add_argument("--skip", action="append", default=[], help="memory name to leave out; repeatable")
    parser.add_argument("--apply", action="store_true", help="write; without it this only lists")
    asyncio.run(run(parser.parse_args()))


if __name__ == "__main__":
    main()
