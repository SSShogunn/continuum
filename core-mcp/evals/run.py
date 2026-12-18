import argparse
import asyncio
import json
import os
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import asyncpg

from app.infra import pg
from app.memory import store, upsert

DEFAULT_DB = "postgresql://continuum:devonly@127.0.0.1:55432/continuum_v2"
TABLES = ("fact", "note", "instruction", "job", "source", "entity_alias", "entity", "attribute_alias", "attribute")
START = datetime(2026, 1, 1, tzinfo=timezone.utc)


def load_env() -> None:
    path = ROOT / ".env"
    for line in path.read_text().splitlines() if path.exists() else []:
        if line.startswith("CONTINUUM_FACT_EXTRACTION_"):
            key, value = line.split("=", 1)
            os.environ.setdefault(key, value.strip().strip('"'))


async def embed(_: str) -> list[float]:
    return [1.0] + [0.0] * 383


def matches(expected: list[str], actual: tuple[str, str, str]) -> bool:
    return all(got.casefold() in want.casefold().split("|") for want, got in zip(expected, actual))


async def stored(conn, owner: str) -> tuple[list, int, int, str]:
    facts = await conn.fetch(
        "SELECT e.name, f.attribute, coalesce(f.value_text, v.name) AS value FROM fact f "
        "JOIN entity e ON e.id = f.entity_id LEFT JOIN entity v ON v.id = f.value_entity_id "
        "WHERE f.owner = $1 AND f.valid_to IS NULL",
        owner,
    )
    everything = await conn.fetchval(
        "SELECT concat((SELECT string_agg(text, ' ') FROM source WHERE owner = $1), "
        "(SELECT string_agg(concat(statement, ' ', quote, ' ', value_text), ' ') FROM fact WHERE owner = $1), "
        "(SELECT string_agg(concat(title, ' ', body), ' ') FROM note WHERE owner = $1), "
        "(SELECT string_agg(text, ' ') FROM instruction WHERE owner = $1))",
        owner,
    )
    return (
        [tuple(row) for row in facts],
        await conn.fetchval("SELECT count(*) FROM note WHERE owner = $1", owner),
        await conn.fetchval("SELECT count(*) FROM instruction WHERE owner = $1", owner),
        everything,
    )


async def run_case(pool, case: dict, run: int) -> dict:
    owner = f"eval{run}_{case['id']}"
    async with pool.acquire() as conn:
        for table in TABLES:
            await conn.execute(f"DELETE FROM {table} WHERE owner = $1", owner)
        texts = [(text, "save", "") for text in case.get("before", [])]
        texts.append((case["text"], case.get("kind", "save"), case.get("project", "")))
        try:
            for day, (text, kind, project) in enumerate(texts):
                result = await upsert.ingest(
                    conn, owner, text, kind=kind, project=project,
                    reference_time=START + timedelta(days=day), embed=embed,
                )
        except Exception as exc:
            return {"case": case, "passed": False, "error": f"{type(exc).__name__}: {exc}"[:200]}
        facts, notes, instructions, everything = await stored(conn, owner)
        same = {await store.find_entity(conn, owner, name) for name in case.get("same", [])}
        renamed_ok = not case.get("same") or (len(same) == 1 and None not in same)

    remaining = list(facts)
    missing = []
    for expected in case["facts"]:
        found = next((fact for fact in remaining if matches(expected, fact)), None)
        if found:
            remaining.remove(found)
        else:
            missing.append(expected)
    for allowed in case.get("allow", []):
        found = next((fact for fact in remaining if matches(allowed, fact)), None)
        if found:
            remaining.remove(found)
    extra_allowed = len(facts) - len(remaining) - (len(case["facts"]) - len(missing))
    leaked = [secret for secret in case.get("forbid", []) if secret in everything]
    notes_ok = case["notes"] is None or notes == case["notes"]
    instructions_ok = case["instructions"] is None or instructions == case["instructions"]
    return {
        "case": case,
        "passed": not (missing or remaining or leaked) and renamed_ok and notes_ok and instructions_ok,
        "expected": len(case["facts"]),
        "found": len(case["facts"]) - len(missing),
        "stored": len(facts) - extra_allowed,
        "rejected": result.rejected,
        "missing": missing,
        "extra": remaining,
        "notes": None if notes_ok else notes,
        "instructions": None if instructions_ok else instructions,
        "leaked": leaked,
        "not_linked": None if renamed_ok else case["same"],
    }


def report(results: list[dict], split: str, show: bool) -> None:
    rows = [row for row in results if row["case"]["split"] == split]
    if not rows:
        return
    totals = Counter()
    for row in rows:
        totals.update({key: row.get(key, 0) for key in ("expected", "found", "stored")})
        totals["passed"] += row["passed"]
        totals["notes"] += row.get("notes") is not None
        totals["instructions"] += row.get("instructions") is not None
        totals["leaks"] += len(row.get("leaked", []))
        totals["errors"] += "error" in row
    print(
        f"{split:8} passed {totals['passed']}/{len(rows)}  "
        f"fact recall {totals['found']}/{totals['expected']}  "
        f"fact precision {totals['found']}/{totals['stored']}  "
        f"wrong notes {totals['notes']}  wrong instructions {totals['instructions']}  "
        f"leaks {totals['leaks']}  errors {totals['errors']}"
    )
    if not show:
        return
    for row in rows:
        if not row["passed"]:
            detail = {key: row[key] for key in ("error", "missing", "extra", "notes", "instructions", "leaked", "not_linked", "rejected")
                      if row.get(key) not in (None, [])}
            print(f"  {row['case']['id']}: {detail}")


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", default=DEFAULT_DB)
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--split", choices=("dev", "holdout"))
    parser.add_argument("--quiet", action="store_true")
    parser.add_argument("--only", help="comma-separated case ids")
    args = parser.parse_args()
    if not urlparse(args.database).path.endswith(("_v2", "_test")):
        raise SystemExit("The eval deletes rows. Use a database whose name ends in _v2 or _test.")
    load_env()

    cases = json.loads((ROOT / "evals" / "cases.json").read_text())
    cases = [case for case in cases if not args.split or case["split"] == args.split]
    if args.only:
        cases = [case for case in cases if case["id"] in args.only.split(",")]
    pool = await asyncpg.create_pool(args.database, init=pg._init_connection, min_size=1, max_size=6)
    before = await pool.fetchval("SELECT coalesce(sum(tokens_in + tokens_out), 0) FROM extraction_cache")
    for run in range(1, args.runs + 1):
        results = await asyncio.gather(*(run_case(pool, case, run) for case in cases))
        print(f"-- run {run}")
        report(results, "dev", not args.quiet)
        report(results, "holdout", False)
    after = await pool.fetchval("SELECT coalesce(sum(tokens_in + tokens_out), 0) FROM extraction_cache")
    print(f"new tokens: {after - before}")
    await pool.close()


if __name__ == "__main__":
    asyncio.run(main())
