import asyncio
import os
import sys

import asyncpg
from dotenv import load_dotenv

from ..redaction import redact_field

FIELDS = ("arguments", "response", "error")
BATCH = 500


async def scrub(conn, apply: bool) -> int:
    changed, last = 0, 0
    while True:
        rows = await conn.fetch(
            "SELECT id, arguments, response, error FROM requests WHERE id > $1 ORDER BY id LIMIT $2", last, BATCH
        )
        if not rows:
            return changed
        last = rows[-1]["id"]
        for row in rows:
            cleaned = [None if row[field] is None else redact_field(row[field]) for field in FIELDS]
            if cleaned == [row[field] for field in FIELDS]:
                continue
            changed += 1
            if apply:
                await conn.execute(
                    "UPDATE requests SET arguments = $2, response = $3, error = $4 WHERE id = $1", row["id"], *cleaned
                )


async def main(apply: bool) -> None:
    load_dotenv()
    conn = await asyncpg.connect(os.environ["CONTINUUM_DATABASE_URL"])
    try:
        changed = await scrub(conn, apply)
    finally:
        await conn.close()
    print(f"{changed} rows redacted" if apply else f"{changed} rows would be redacted; run with --apply to change them")


if __name__ == "__main__":
    asyncio.run(main("--apply" in sys.argv[1:]))
