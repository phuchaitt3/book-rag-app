"""The app's own Qdrant search, copy and check (#561), one size per run, on Kaggle.

The targets and the rule are fixed in PREREG-561.md. Data, cases, rate steps and the measuring code
are those of the Qdrant comparison (#491), imported and not copied. What is measured is the app's
code; whether both stores hold the same chunks is decided by the code of #491.

Run: python ships.py --steps 375 --seed 418 --tag full-500k-a --qdrant-bin /tmp/qdrant/qdrant
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from importlib.metadata import version
from pathlib import Path

import bench
import compare
from bench import State, book_uuid, chunk_uuid, say
from bench_lib import MID_BOOKS
from compare_lib import BASE_QPS, split_held
from driver import Drivers, make_engine
from processors import halves
from programs import ENV, QDRANT_URL, run_check, start_redis
from qdrant_arm import QdrantIndex, QdrantServer
from screen import parser, start

from book_rag_api.db import create_engine
from book_rag_api.retrieval import QdrantChunkSearcher
from book_rag_api.vector_index import COLLECTION, VectorIndex
from book_rag_worker.config import WorkerSettings
from book_rag_worker.vector_check import _books
from book_rag_worker.vector_copy import BATCH, copy_book
from book_rag_worker.worker import build_worker

HERE = Path(__file__).resolve().parent
REPO = HERE / "repo"  # the packages in their places, as the lockfile needs them
PASSES = 5
# Seconds from the start of a write until Qdrant is killed. #491 lost its 500 vectors at 5 ms in
# both runs; a small write is saved by then, so the next values are tried until chunks are missing.
KILL_AFTER_S = (0.005, 0.001, 0.0)
PACKAGES = ("numpy", "sqlalchemy", "asyncpg", "pgvector", "qdrant-client", "grpcio", "celery")


@dataclass
class Test:
    r: compare.Run
    server: QdrantServer
    log: Path  # of the check program
    res: dict
    n_books: int
    client: object = None
    index: QdrantIndex = field(init=False)

    def __post_init__(self) -> None:
        self.connect_qdrant()

    def connect_qdrant(self) -> None:
        """The client of the old test, which looks at Qdrant from outside the app."""
        self.client = compare.make_client()
        self.index = QdrantIndex(self.client, COLLECTION, bench.DIM)

    def save(self) -> None:
        bench.save(self.r.st)

    async def check(self, *, full: bool = False) -> dict:
        row = await asyncio.to_thread(run_check, self.log, full=full)
        say("check", row)
        return row

    async def compare_ids(self, moment: str) -> dict:
        conn = await compare.connect()
        try:
            row = self.res["ids"][moment] = await compare.differences(conn, self.index)
        finally:
            await conn.close()
        say("ids", moment, row)
        self.save()
        return row


async def load(st: State, corpus, books: list) -> dict:
    """Postgres as it will be after the switch: no vector index, and a finished job per book."""
    admin = await compare.connect()
    installed = {
        name: await admin.fetchval("SELECT extversion FROM pg_extension WHERE extname = $1", name)
        for name in bench.APP_VERSIONS
    }
    if installed != bench.APP_VERSIONS:
        raise SystemExit(f"installed {installed}, but the app ships {bench.APP_VERSIONS}")
    bm25_sql = await bench.bm25_index_sql(admin)
    await admin.execute("DROP INDEX IF EXISTS ix_chunks_embedding_hnsw, ix_chunks_bm25")
    out = {"copy_s": round(await bench.copy_step(corpus, books), 1)}
    out["vacuum_full_s"] = await bench.timed(admin, "VACUUM FULL chunks")
    out["bm25_s"] = await bench.timed(admin, bm25_sql)
    # A new index starts without this setting of migration 0009, which keeps planning short.
    await admin.execute("ALTER INDEX ix_chunks_bm25 ALTER COLUMN 1 SET STATISTICS 0")
    await admin.execute(
        "INSERT INTO ingestion_jobs (id, book_id, status)"
        " SELECT gen_random_uuid(), id, 'succeeded' FROM books"
    )
    await admin.close()
    bench.save(st)
    return out


async def fill(t: Test) -> None:
    """The check program fills an empty Qdrant; this is also the move and the repair after a lost
    disk."""
    clock = time.perf_counter()
    row = t.res["fill"] = await t.check(full=True)
    row["index"] = await t.index.wait_indexed()
    row["with_index_s"] = round(time.perf_counter() - clock, 1)
    if row["code"]:
        raise RuntimeError("the first fill failed")
    t.res["memory_loaded"] = compare.memory(t.r, t.r.st.args.qdrant_root)
    t.res["qdrant_bytes"] = compare.folder_bytes(t.server.storage)
    await t.compare_ids("after_fill")


async def time_it(call: Callable[[], Awaitable[object]]) -> float:
    t = time.perf_counter()
    await call()
    return round(time.perf_counter() - t, 3)


async def quiet_checks(t: Test) -> None:
    """Passes with nothing to repair and no searches, and the two halves of one on their own."""
    checks = t.res["checks"] = {"quiet": [], "under_load": {}}
    for _ in range(PASSES):
        checks["quiet"].append(await t.check())
        t.save()
    engine = create_engine(bench.ASYNC_DSN, pool_size=1, max_overflow=0)
    index = VectorIndex(QDRANT_URL)
    try:
        checks["halves"] = {
            "qdrant_count_s": [await time_it(index.counts) for _ in range(PASSES)],
            "postgres_query_s": [await time_it(lambda: _books(engine)) for _ in range(PASSES)],
        }
    finally:
        await index.aclose()
        await engine.dispose()
    say("halves", checks["halves"])
    t.save()


async def searches(t: Test, step: str) -> None:
    a = t.r.st.args

    async def one_check(case: str) -> None:
        began = time.time()
        await asyncio.sleep(a.seconds / 2)
        row = await t.check()
        row["after_s"] = round(row.pop("started") - began, 1)
        t.res["checks"]["under_load"][case] = row

    index = VectorIndex(QDRANT_URL)
    drivers = Drivers(t.r.sender_cpus, "app", None, "", a.sender_overflow)
    try:
        searcher = QdrantChunkSearcher(t.r.sessions, index)
        await compare.measure_with(
            t.r, "app", searcher, drivers, compare.qdrant_paths, t.n_books, step, t.res, one_check
        )
    finally:
        drivers.close()
        await index.aclose()


async def added_books(t: Test) -> None:
    """Seconds until a search finds a new book, copied by the function that an upload ends with."""
    added, conn, times = compare.Added(t.r), await compare.connect(), []
    # With a page reader the worker would look for a program that is not installed here.
    worker = build_worker(
        WorkerSettings(redis_url=ENV["REDIS_URL"], qdrant_url=QDRANT_URL, page_reader="none")
    )
    engine = create_engine(bench.ASYNC_DSN, pool_size=1, max_overflow=0)
    index = VectorIndex(QDRANT_URL)
    try:
        searcher = QdrantChunkSearcher(t.r.sessions, index)
        for b in range(compare.ADDED_BOOKS):
            book, clock = added.rows(b)[0], time.perf_counter()
            await added.write_postgres(conn, b)
            in_postgres = time.perf_counter() - clock
            await worker._copy(engine, book)
            copied = time.perf_counter() - clock
            await added.until_found(searcher, b)
            row = {"postgres_s": in_postgres, "copied_s": copied}
            row["found_s"] = time.perf_counter() - clock
            times.append({k: round(v, 3) for k, v in row.items()})
            await t.index.delete_book(book)
            await added.drop(conn, b)
    finally:
        await index.aclose()
        await engine.dispose()
        await conn.close()
    t.res["add_book"] = {"chunks_per_book": added.size, "books": times}
    say("added", times)
    t.save()


async def damage(t: Test) -> None:
    """A book gone, some chunks of a book gone, and a book that Postgres does not have."""
    from qdrant_client import models

    gone, holed = t.r.books[t.n_books - 1], t.r.books[t.n_books - 2]
    holes = [chunk_uuid(i) for i in range(holed.start, holed.end, 3)]
    unknown, ids, vectors = compare.Added(t.r).rows(0)
    await t.index.delete_book(book_uuid(gone.index))
    await t.client.delete(
        COLLECTION,
        points_selector=models.PointIdsList(points=[str(i) for i in holes]),
        wait=True,
    )
    await t.index.upsert([unknown] * len(ids), ids, vectors.tolist())
    before = await t.compare_ids("damaged")
    wanted = {"missing_in_qdrant": gone.size + len(holes), "only_in_qdrant": len(ids)}
    if {k: before[k] for k in wanted} != wanted:
        raise RuntimeError(f"the damage is {before}, not {wanted}")
    t.res["checks"]["repair"] = await t.check()
    await t.compare_ids("after_damage")


class KilledIndex(VectorIndex):
    """The app's index, but Qdrant is killed while write number `last` is on its way."""

    def __init__(self, server: QdrantServer, last: int, kill_after_s: float) -> None:
        super().__init__(QDRANT_URL)
        self.server, self.last, self.writes = server, last, 0
        self.kill_after_s = kill_after_s

    async def upsert(self, *args) -> None:
        self.writes += 1
        if self.writes < self.last:
            return await super().upsert(*args)
        write = asyncio.create_task(super().upsert(*args))
        await asyncio.sleep(0)  # the write starts: preparing it holds up this thread
        await asyncio.sleep(self.kill_after_s)
        self.server.kill()
        await write


async def killed_copy(t: Test, book: uuid.UUID, writes: int, kill_after_s: float) -> dict:
    """Copy a book with the app's code, kill Qdrant during its last write, and start it again."""
    out: dict = {"kill_after_s": kill_after_s}
    engine = create_engine(bench.ASYNC_DSN, pool_size=1, max_overflow=0)
    index = KilledIndex(t.server, writes, kill_after_s)
    try:
        await copy_book(engine, index, book)
    except ConnectionError as error:
        out["copy_failed"] = repr(error)[:200]
    finally:
        await index.aclose()
        await engine.dispose()
    if index.writes != writes or "copy_failed" not in out:
        raise RuntimeError(f"Qdrant was not killed during the copy: {out}")
    out["writes"] = index.writes
    await t.client.close()
    out["restart_s"] = t.server.start()
    t.connect_qdrant()
    return out


async def crash(t: Test) -> None:
    """Qdrant dies in the middle of a book's copy; one check has to put it right."""
    added, conn = compare.Added(t.r), await compare.connect()
    book = added.rows(1)[0]
    await added.write_postgres(conn, 1)
    out = t.res["crash"] = {"tries": []}
    for kill_after_s in KILL_AFTER_S:
        tried = await killed_copy(t, book, -(-added.size // BATCH), kill_after_s)
        tried["missing"] = (await t.compare_ids("crashed"))["missing_in_qdrant"]
        out["tries"].append(tried)
        if tried["missing"]:
            break
        await t.index.delete_book(book)  # the write was saved before the kill: once more
    out["check"] = await t.check()
    await t.compare_ids("after_crash")
    await t.index.delete_book(book)
    await added.drop(conn, 1)
    await conn.close()


async def job_memory(t: Test) -> None:
    added, conn = compare.Added(t.r), await compare.connect()
    book = added.rows(2)[0]
    await added.write_postgres(conn, 2)
    p = await asyncio.to_thread(
        subprocess.run,
        [sys.executable, str(HERE / "job_copy.py"), str(book)],
        env={**os.environ, **ENV},
        capture_output=True,
        text=True,
        timeout=600,
    )
    if p.returncode:
        raise RuntimeError(f"job_copy.py failed: {p.stderr[-1500:]}")
    t.res["job_copy"] = json.loads(p.stdout.splitlines()[-1])
    say("job copy", t.res["job_copy"])
    await t.compare_ids("after_job_copy")
    await conn.close()


async def run(st: State) -> None:
    from sqlalchemy.ext.asyncio import async_sessionmaker

    a = st.args
    st.results["versions"] = {name: version(name) for name in PACKAGES}
    st.results["qdrant"] = bench.sh(f"{a.qdrant_bin} --version")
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
    step = str(books[n_books - 1].end)
    res = {"books": n_books, "chunks": int(step), "ids": {}}
    st.results["steps"] = {step: res}
    res["load"] = {**await load(st, corpus, books), **await compare.fresh_postgres(r)}

    out = Path(a.out)
    redis = start_redis()
    server = QdrantServer(a.qdrant_bin, a.qdrant_root, out / f"qdrant-{a.tag}.log")
    server.wipe()
    server.start()
    t = Test(r, server, out / f"check-{a.tag}.log", res, n_books)
    try:
        for part in (
            fill,
            quiet_checks,
            lambda t: searches(t, step),
            added_books,
            damage,
            crash,
            job_memory,
        ):
            bench.guard(st)
            await part(t)
        res["memory_after"] = compare.memory(r, a.qdrant_root)
    finally:
        await t.client.close()
        server.stop()
        redis.terminate()
        await engine.dispose()


if __name__ == "__main__":
    bench.ALEMBIC_INI = REPO / "apps" / "api" / "alembic.ini"
    p = parser(max_hours=5)
    p.set_defaults(n_queries=200)  # case D, as in #491
    p.add_argument("--seconds", type=float, default=300, help="length of the run at 5/s, per case")
    p.add_argument("--rate-seconds", type=float, default=30)
    p.add_argument("--qps", type=float, default=BASE_QPS)
    p.add_argument("--seed", default="418")
    p.add_argument("--sender-overflow", type=int, default=0)
    p.add_argument("--qdrant-bin", required=True)
    p.add_argument("--qdrant-root", default="/tmp/qdrant-data")
    p.add_argument("--no-setup", action="store_true", help="Postgres is already running")
    start(p.parse_args(), run)
