"""Full run of the Postgres settings that passed the screening (#521), one size per kernel.

Part 2 of PREREG-521.md. The cases, the queries, the rate steps and the measuring code are those of
the Qdrant comparison (#491), imported and not copied.

Run: python full.py --steps 375 --first index --seed 418 --tag full-500k-a --out results
"""

from __future__ import annotations

import time
from dataclasses import replace

import bench
import compare
from bench import State, say
from bench_lib import MID_BOOKS
from compare_lib import BASE_QPS, HNSW_SQL, split_held
from driver import Drivers, make_engine
from processors import halves
from screen import parser, start
from screen_lib import CANDIDATES, CHOSEN, tune_sql
from tuned_search import CandidateSearcher

# Where Postgres keeps the vectors: `external` (outside the row) is what the app ships.
STORAGE = {"index": "EXTERNAL", "inline": "PLAIN"}
FORCE = {"index": bench.FORCE_INDEX, "inline": []}


async def candidate(r: compare.Run, name: str, bm25_sql: str, n_books: int, step: str) -> dict:
    res: dict = {}
    r.st.results["steps"][step][name] = res
    conn, started = await compare.connect(), time.time()
    await conn.execute("DROP INDEX IF EXISTS ix_chunks_embedding_hnsw, ix_chunks_bm25")
    await conn.execute(f"ALTER TABLE chunks ALTER COLUMN embedding SET STORAGE {STORAGE[name]}")
    # The rewrite moves the stored vectors to where the setting says.
    res["vacuum_full_s"] = await bench.timed(conn, "VACUUM FULL chunks")
    res["bm25_s"] = await bench.timed(conn, bm25_sql)
    # A new index starts without this setting of migration 0009, which keeps planning short.
    await conn.execute("ALTER INDEX ix_chunks_bm25 ALTER COLUMN 1 SET STATISTICS 0")
    await conn.close()
    res.update(await compare.fresh_postgres(r))
    conn = await compare.connect()
    res["hnsw_s"] = await bench.timed(conn, HNSW_SQL)
    res["disk"] = await compare.disk(conn)
    res["rows_bytes"] = await conn.fetchval("SELECT pg_relation_size('chunks')")
    await conn.close()
    bench.save(r.st)
    tune = {"tune": tune_sql(*CHOSEN), "force": FORCE[name]}
    res["settings"] = tune
    drivers = Drivers(r.sender_cpus, "postgres", None, "", r.st.args.sender_overflow, tune)
    try:
        searcher = CandidateSearcher(r.sessions, **tune)
        await compare.judged_cases(
            r, name, searcher, drivers, bench.scan_counts, n_books, step, res
        )
    finally:
        drivers.close()
    res["arm_s"] = round(time.time() - started, 1)
    bench.save(r.st)
    return res


async def run(st: State) -> None:
    from sqlalchemy.ext.asyncio import async_sessionmaker

    a = st.args
    senders, stores = halves()
    st.results["processors"] = {"senders": sorted(senders), "stores": sorted(stores)}
    n_books = MID_BOOKS + 1 + a.steps
    books, corpus, added_vec, added_text = compare.load_corpus(st, a.steps)
    tuning, measured = split_held(corpus.held_by_book, compare.TUNING_PER_BOOK)
    engine = make_engine(30, 60)
    r = compare.Run(
        st,
        replace(corpus, held_by_book=measured),
        replace(corpus, held_by_book=tuning),
        added_vec,
        added_text,
        books,
        async_sessionmaker(engine, expire_on_commit=False),
        engine,
        senders,
        stores,
    )
    admin = await compare.connect()
    installed = {
        name: await admin.fetchval("SELECT extversion FROM pg_extension WHERE extname = $1", name)
        for name in bench.APP_VERSIONS
    }
    if installed != bench.APP_VERSIONS:
        raise SystemExit(f"installed {installed}, but the app ships {bench.APP_VERSIONS}")
    bm25_sql = await bench.bm25_index_sql(admin)
    await admin.execute("DROP INDEX IF EXISTS ix_chunks_embedding_hnsw, ix_chunks_bm25")
    await admin.close()
    step = str(books[n_books - 1].end)
    st.results["steps"] = {step: {}}
    st.results["timings"]["copy_s"] = round(await bench.copy_step(corpus, books), 1)
    for name in (a.first, *(c for c in CANDIDATES if c != a.first)):
        res = await candidate(r, name, bm25_sql, n_books, step)
        say(name, {case: row["recall_mean"] for case, row in res["cases"].items()})
    await engine.dispose()


if __name__ == "__main__":
    p = parser(max_hours=5)
    p.add_argument("--first", choices=CANDIDATES, default="index")
    p.add_argument("--seconds", type=float, default=300, help="length of the run at 5/s, per case")
    p.add_argument("--rate-seconds", type=float, default=30)
    p.add_argument("--qps", type=float, default=BASE_QPS)
    p.add_argument("--seed", default="418")
    p.add_argument("--sender-overflow", type=int, default=0)
    p.add_argument("--no-setup", action="store_true", help="Postgres is already running")
    start(p.parse_args(), run)
