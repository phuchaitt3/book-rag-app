"""Local check of design 4's ten-book search: ranking all books against one search per book (#423).

Same passages, book layout and queries as `bm25_bench.py`, without designs 1 to 3. Both library
sizes sit side by side in two databases, and every query runs on both sizes and both forms in turn,
so drift of the machine cannot favour one of them. Laptop times are not Kaggle times: compare the
two forms, not either form with the ADR's limits.

  python ten_book_check.py load --texts texts.json --normal-books 23 --dsn postgresql://.../t20
  python ten_book_check.py load --texts texts.json --normal-books 503 --dsn postgresql://.../t200
  python ten_book_check.py time --texts texts.json --dsn .../t20 --dsn .../t200 --out result.json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import random
import statistics
import time
from pathlib import Path
from typing import Any

import bm25_bench as bench
import designs
from bm25_lib import K, layout, same_top
from old_search import SCHEMA

BOOKS = layout(375, 503, 20, bench.BIG_FACTOR, bench.MID_FACTOR)
FORMS = {"now": designs.pgts_search, "union": designs.pgts_union}
WARM_UP = 10  # untimed queries per case


def corpus(path: str) -> bench.Corpus:
    return bench.build_corpus(json.loads(Path(path).read_text(encoding="utf-8")), BOOKS, 0)


def n_books(normal: int) -> int:
    return 1 + bench.MID_BOOKS + normal


async def load(args: argparse.Namespace) -> None:
    import asyncpg

    books = BOOKS[: n_books(args.normal_books)]
    copy_s = await bench.copy_step(corpus(args.texts), books)
    admin = await asyncpg.connect(bench.DSN)
    await admin.execute("VACUUM FULL chunks")
    built = await bench.build_pgts(admin)
    await admin.execute("ANALYZE")
    count = await admin.fetchval("SELECT count(*) FROM chunks")
    bench.say(f"{count} chunks in {len(books)} books, copy {copy_s:.0f} s, {built}")
    await admin.close()


def params(spec: bench.Spec, limit: int = K) -> dict[str, Any]:
    return {"book_ids": bench.ids_of(spec), "owner_id": bench.OWNER, "query": spec.qtext,
            "limit": limit}  # fmt: skip


async def measure(args: argparse.Namespace) -> None:
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    c = corpus(args.texts)
    conns, sizes = [], []
    for dsn in args.dsn:
        engine = create_async_engine(
            dsn.replace("postgresql://", "postgresql+asyncpg://", 1),
            connect_args={"statement_cache_size": 0, "server_settings": designs.PGTS_SETTINGS},
        )
        conns.append(await engine.connect())
        got = await conns[-1].execute(text("SELECT count(*), count(DISTINCT book_id) FROM chunks"))
        sizes.append(tuple(got.one()))
    out: dict[str, Any] = {"n": args.n, "cases": {}, "plans": {}}
    for case in ("A", "B", "C"):
        specs = [
            bench.make_specs(case, WARM_UP + args.n, random.Random(f"ten-{case}"), c, books)
            for _, books in sizes
        ]
        ms: dict[tuple[int, str], list[float]] = {(s, f): [] for s in (0, 1) for f in FORMS}
        differ, swaps, order = [0, 0], [0, 0], random.Random(case)
        for i in range(WARM_UP + args.n):
            ids: dict[tuple[int, str], list[Any]] = {}
            for size, form in order.sample(sorted(ms), len(ms)):
                spec = specs[size][i]
                stmt = FORMS[form](len(spec.books))
                t = time.perf_counter()
                rows = (await conns[size].execute(stmt, params(spec))).all()
                took = (time.perf_counter() - t) * 1000
                ids[size, form] = [r.id for r in rows]
                if i >= WARM_UP:
                    ms[size, form].append(took)
            for size in (0, 1):
                if ids[size, "now"] != ids[size, "union"]:
                    spec = specs[size][i]
                    stmt = FORMS["union"](len(spec.books))
                    more = (await conns[size].execute(stmt, params(spec, 2 * K))).all()
                    ok = same_top(ids[size, "now"], [(r.id, r.score) for r in more])
                    (swaps if ok else differ)[size] += 1
        res: dict[str, Any] = {}
        for form in FORMS:
            small, large = ms[0, form], ms[1, form]
            res[form] = {
                "p50_small": round(statistics.median(small), 1),
                "p50_large": round(statistics.median(large), 1),
                "p95_large": round(statistics.quantiles(large, n=20)[-1], 1),
                "growth": round(statistics.median(large) / statistics.median(small), 2),
            }
        res["queries_with_equal_scores_swapped"] = swaps
        res["queries_with_a_different_top"] = differ
        out["cases"][case] = res
        bench.say(case, json.dumps(res))
        for size in (0, 1):
            for form, make in FORMS.items():
                spec = specs[size][WARM_UP]
                stmt = text("EXPLAIN (ANALYZE, BUFFERS) " + make(len(spec.books)).text)
                rows = (await conns[size].execute(stmt, params(spec))).all()
                out["plans"][f"{case}-{sizes[size][0]}-{form}"] = [r[0] for r in rows]
    out["sizes"] = sizes
    if args.out:
        text_out = json.dumps(out, indent=1)
        await asyncio.to_thread(Path(args.out).write_text, text_out, encoding="utf-8")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("command", choices=("load", "time"))
    p.add_argument("--texts", required=True, help="JSON list of passages, in dataset order")
    p.add_argument("--dsn", required=True, action="append", help="time: smaller library first")
    p.add_argument("--normal-books", type=int, default=23)
    p.add_argument("--n", type=int, default=100, help="timed queries per case")
    p.add_argument("--out")
    args = p.parse_args()
    if args.command == "time":
        asyncio.run(measure(args))
        return
    from alembic import command
    from alembic.config import Config

    bench.DSN = args.dsn[0]
    cfg = Config(str(bench.ALEMBIC_INI))
    url = bench.DSN.replace("postgresql://", "postgresql+asyncpg://", 1)
    cfg.set_main_option("sqlalchemy.url", url)
    command.upgrade(cfg, SCHEMA)  # env.py runs its own event loop, so not inside ours
    asyncio.run(load(args))


if __name__ == "__main__":
    main()
