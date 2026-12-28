"""Screening of Postgres settings for the vector search (#521). Runs in a Kaggle CPU kernel.

Part 1 of PREREG-521.md: tuning queries only, nothing from it is a result. Data, books, queries and
the Postgres setup come from the pgvector scale test (#418), the processor clock and the split of
the queries from the Qdrant comparison (#491), imported and not copied.

Run: python screen.py --steps 375 --tag screen-500k --out results
"""

from __future__ import annotations

import argparse
import asyncio
import os
import random
import sys
import time
from collections.abc import Awaitable, Callable
from dataclasses import replace
from pathlib import Path

import bench
from bench import OWNER, K, State, Stop, book_uuid, say
from bench_lib import JUDGED_CASES, MID_BOOKS, cpu_info
from compare import CpuClock, connect, load_corpus
from compare_lib import HNSW_SQL, split_held
from driver import make_engine
from screen_lib import EFS, INDEX_CASES, index_settings, label, tune_sql
from tuned_search import Tuned

TUNING_PER_BOOK = 5
WARM_CALLS = 30
PLANS = 3  # per case and arm: the path taken and the pages read


async def measure(st: State, r: dict, case: str, tune: list[str]) -> dict:
    """One case with one setting: recall, times, processor time, path and pages."""
    bench.guard(st)
    c, searcher = r["tuning"], Tuned(r["sessions"], tune)
    warm = bench.make_specs(case, WARM_CALLS, random.Random(f"warm-{case}"), c, r["n_books"])
    await bench.sequential(searcher, warm)  # discarded
    specs = bench.make_specs(
        case, st.args.n_queries, random.Random(f"screen-{case}"), c, r["n_books"]
    )
    clock = CpuClock()
    calls = await bench.sequential(searcher, specs)
    cpu = clock.used(len(specs))
    row = {
        **bench.seq_report(calls),
        **bench.recall_report(c, specs, calls),
        "postgres_ms": cpu["postgres_ms"],
        "plans": [],
    }
    for spec in specs[:PLANS]:
        facts = await plan(r, spec, tune)
        row["plans"].append({k: facts[k] for k in ("path", "execution_ms", "pages")})
    return row


async def plan(r: dict, spec, tune: list[str]) -> dict:
    ids = [book_uuid(b) for b in spec.books]
    await Tuned(r["sessions"], tune).vector_search(ids, spec.qvec.tolist(), K, owner_id=OWNER)
    statement, params = r["capture"].last["vec"]
    settings = ["SET LOCAL hnsw.iterative_scan = strict_order", *tune]
    return bench.plan_facts(await bench.explain(statement, params, settings))


async def own_choice(r: dict) -> dict:
    """The path Postgres picks by itself, per search effort and case."""
    out: dict = {}
    for ef in EFS:
        out[str(ef)] = {}
        for case in JUDGED_CASES:
            spec = bench.make_specs(case, 1, random.Random("path"), r["tuning"], r["n_books"])[0]
            facts = await plan(r, spec, tune_sql(ef, "strict_order"))
            out[str(ef)][case] = facts["path"]
    return out


async def run(st: State) -> None:
    from sqlalchemy.ext.asyncio import async_sessionmaker

    a, res = st.args, st.results
    n_books = MID_BOOKS + 1 + a.steps
    books, corpus, _, _ = load_corpus(st, a.steps)
    tuning, _ = split_held(corpus.held_by_book, TUNING_PER_BOOK)
    engine = make_engine(5, 5)
    r = {
        "tuning": replace(corpus, held_by_book=tuning),
        "sessions": async_sessionmaker(engine, expire_on_commit=False),
        "capture": bench.Capture(engine),
        "n_books": n_books,
    }
    admin = await connect()
    installed = {
        name: await admin.fetchval("SELECT extversion FROM pg_extension WHERE extname = $1", name)
        for name in bench.APP_VERSIONS
    }
    if installed != bench.APP_VERSIONS:
        raise SystemExit(f"installed {installed}, but the app ships {bench.APP_VERSIONS}")
    res["chunks"], times = books[n_books - 1].end, res["timings"]

    async def step(name: str, sql: str) -> None:
        bench.guard(st)
        times[name] = await bench.timed(admin, sql)
        say(name, times[name])
        bench.save(st)

    async def arm(name: str, cases, tune: list[str]) -> dict:
        out: dict = {}
        for case in cases:
            out[case] = await measure(st, r, case, tune)
            x = out[case]
            say(name, case, x["recall_mean"], x["p50_ms"], x["p95_ms"], x["postgres_ms"])
        return out

    # The keyword index plays no part here, and loading without it is faster.
    await admin.execute("DROP INDEX IF EXISTS ix_chunks_embedding_hnsw, ix_chunks_bm25")
    times["copy_s"] = round(await bench.copy_step(corpus, books), 1)
    await step("vacuum_full_s", "VACUUM FULL chunks")
    await step("hnsw_s", HNSW_SQL)
    await step("analyze_s", "VACUUM (ANALYZE)")
    res["table_bytes"] = await admin.fetchval("SELECT pg_table_size('chunks')")

    res["shipped"] = await arm("shipped", JUDGED_CASES, [])
    res["index"] = {}
    for ef, order in index_settings():
        name = label(ef, order)
        tune = [*tune_sql(ef, order), *bench.FORCE_INDEX]
        res["index"][name] = await arm(name, INDEX_CASES, tune)
        bench.save(st)
    res["own_choice"] = await own_choice(r)
    bench.save(st)

    await step("drop_hnsw_s", "DROP INDEX ix_chunks_embedding_hnsw")
    res["exact"] = await arm("exact", JUDGED_CASES, [])
    # The rewrite moves every stored vector into its row.
    await admin.execute("ALTER TABLE chunks ALTER COLUMN embedding SET STORAGE PLAIN")
    await step("inline_rewrite_s", "VACUUM FULL chunks")
    await step("inline_analyze_s", "VACUUM (ANALYZE)")
    res["inline_table_bytes"] = await admin.fetchval("SELECT pg_table_size('chunks')")
    res["inline"] = await arm("inline", JUDGED_CASES, [])
    bench.save(st)
    await step("inline_hnsw_s", HNSW_SQL)
    res["inline_own_choice"] = await own_choice(r)
    await admin.close()
    await engine.dispose()


def start(args: argparse.Namespace, work: Callable[[State], Awaitable[None]]) -> None:
    """Set up Postgres with the app's schema, run `work`, and save what it measured."""
    st = State(args, time.time(), {"args": vars(args), "timings": {}})
    st.results["machine"] = {
        "cores": os.cpu_count(),
        **cpu_info(),
        "mem_total": bench.meminfo()["MemTotal"],
        "python": sys.version,
    }
    Path(args.out).mkdir(parents=True, exist_ok=True)
    try:
        st.results["postgres_settings"] = bench.setup_postgres(args)
        from alembic import command
        from alembic.config import Config

        cfg = Config(str(bench.ALEMBIC_INI))
        cfg.set_main_option("sqlalchemy.url", bench.ASYNC_DSN)
        command.upgrade(cfg, "head")
        asyncio.run(work(st))
        st.results["finished"] = True
    except Stop as exc:
        st.results["stopped"] = str(exc)
        say("STOPPED:", exc)
    finally:
        st.results["total_s"] = round(time.time() - st.started, 1)
        bench.save(st)


def parser(max_hours: float) -> argparse.ArgumentParser:
    """The options that the screening and the full run share."""
    p = argparse.ArgumentParser()
    p.add_argument("--small-size", type=int, default=1000)
    p.add_argument("--steps", type=int, default=75, help="normal books")
    p.add_argument("--n-queries", type=int, default=100)
    p.add_argument("--held-small", type=int, default=20)
    p.add_argument("--cutoff", type=int, default=200)
    p.add_argument("--max-hours", type=float, default=max_hours)
    p.add_argument("--tag", default="run")
    p.add_argument("--out", default="results")
    p.add_argument("--pgdata", default="/tmp/pgdata")
    return p


if __name__ == "__main__":
    start(parser(max_hours=1).parse_args(), run)
