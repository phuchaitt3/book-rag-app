"""Keyword search for a user with few chunks in a 20,000-chunk library, and the index build (#461).

The search reads the shared index until it has 30 chunks of the user or no match is left, so a user
with few chunks among many others is its slow case. Checked here through the app's own searcher:
the time, and that no matching chunk is missing.

Library: 20,000 chunks in books of 375, each chunk two halves of random real Vietnamese chunks
(`other_books.jsonl` of quality_corpus.py), so word frequencies are realistic. Small users: one
book of 5 chunks; three books of 5; ten books of 5. Beside them one and ten normal books. Queries:
the 208 blind questions, one at a time, after a warm-up pass.

  DATA_DIR=<folder> uv run python experiments/bm25-options/small_user.py [--chunks N]
"""

# ruff: noqa: E402
from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import statistics
import sys
import time
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "infra" / "db"))
import asyncpg  # type: ignore[import-untyped]
from alembic import command
from alembic.config import Config
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from throwaway_db import postgres

from book_rag_api.retrieval import SqlChunkSearcher

BOOK = 375
LIMIT = 30
SMALL = {"small-1": 1, "small-3": 3, "small-10": 10}  # user: books of 5 chunks


def lines(path: Path) -> list[dict[str, Any]]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x]


async def load(
    conn: Any, owner: str, n_books: int, size: int, real: list[str], rng: random.Random
) -> list[UUID]:
    books = [uuid4() for _ in range(n_books)]
    await conn.executemany(
        "INSERT INTO books (id, title, owner_id) VALUES ($1, $2, $3)",
        [(b, f"{owner} {i}", owner) for i, b in enumerate(books)],
    )
    rows = []
    for b in books:
        for o in range(size):
            x, y = rng.choice(real), rng.choice(real)
            rows.append((uuid4(), b, o, x[: len(x) // 2] + " " + y[len(y) // 2 :]))
    await conn.copy_records_to_table(
        "chunks", records=rows, columns=["id", "book_id", "ordinal", "text"]
    )
    return books


async def missing(conn: Any, books: list[UUID], query: str, got: list[UUID]) -> int:
    """Matching chunks the search should have returned but did not (0 when it is complete)."""
    match = await conn.fetchval(
        "SELECT count(*) FROM chunks WHERE book_id = ANY($1) AND tsvector_to_array(tsv_bi)"
        " && tsvector_to_array(to_tsvector('simple', $2))",
        books,
        query,
    )
    return max(0, min(match, LIMIT) - len(got))


async def run(url: str, chunks: int) -> dict[str, Any]:
    rng = random.Random(461)
    real = [
        t for b in lines(Path(os.environ["DATA_DIR"]) / "other_books.jsonl") for t in b["chunks"]
    ]
    questions = ROOT / "experiments" / "book-testset" / "questions.jsonl"
    queries = [r["question"] for r in lines(questions) if r["kind"] == "blind"]
    conn = await asyncpg.connect(url.replace("+asyncpg", ""))
    index = await conn.fetchval("SELECT pg_get_indexdef('ix_chunks_bm25'::regclass)")
    await conn.execute("DROP INDEX ix_chunks_bm25")
    normal = await load(conn, "library", chunks // BOOK, BOOK, real, rng)
    users = {u: await load(conn, u, n, 5, real, rng) for u, n in SMALL.items()}
    start = time.perf_counter()
    await conn.execute(index)
    build = time.perf_counter() - start
    await conn.execute("ALTER INDEX ix_chunks_bm25 ALTER COLUMN 1 SET STATISTICS 0")
    await conn.execute("VACUUM ANALYZE chunks")
    # Autovacuum would do this in a running app; without it the planner picks a plan that
    # scores every chunk outside the index (1.7 s instead of 1 ms at 1,500 chunks).
    await conn.execute("ANALYZE books")
    await conn.execute("ANALYZE chunks")
    report: dict[str, Any] = {
        "chunks": await conn.fetchval("SELECT count(*) FROM chunks"),
        "index_build_s": round(build, 1),
        "index_mb": round(await conn.fetchval("SELECT pg_relation_size('ix_chunks_bm25')") / 1e6),
        "cases": {},
    }
    print(json.dumps(report), flush=True)
    engine = create_async_engine(url)
    searcher = SqlChunkSearcher(async_sessionmaker(engine))
    cases = {u: (u, b) for u, b in users.items()}
    cases |= {"normal-1": ("library", normal[:1]), "normal-10": ("library", normal[:10])}
    for case, (owner, books) in cases.items():
        for q in queries[:20]:  # warm-up
            await searcher.text_search(books, q, LIMIT, owner_id=owner)
        ms, lost, found = [], 0, []
        for q in queries:
            start = time.perf_counter()
            got = await searcher.text_search(books, q, LIMIT, owner_id=owner)
            ms.append((time.perf_counter() - start) * 1000)
            found.append(len(got))
            lost += await missing(conn, books, q, [c.id for c in got]) > 0
        report["cases"][case] = {
            "p50_ms": round(statistics.median(ms), 1),
            "p95_ms": round(statistics.quantiles(ms, n=20)[18], 1),
            "max_ms": round(max(ms), 1),
            "median_results": statistics.median(found),
            "searches_missing_a_match": lost,
        }
        print(case, report["cases"][case], flush=True)
    await engine.dispose()
    await conn.close()
    return report


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--chunks", type=int, default=20_000)
    a = p.parse_args()
    with postgres().with_name("pgts461-small-user") as pg:
        url = pg.get_connection_url()
        cfg = Config(str(ROOT / "apps" / "api" / "alembic.ini"))
        cfg.set_main_option("sqlalchemy.url", url)
        command.upgrade(cfg, "head")
        report = asyncio.run(run(url, a.chunks))
    out = Path(os.environ["DATA_DIR"]) / f"small-user-{a.chunks}.json"
    out.write_text(json.dumps(report, indent=1), encoding="utf-8")
    print("wrote", out)


if __name__ == "__main__":
    main()
