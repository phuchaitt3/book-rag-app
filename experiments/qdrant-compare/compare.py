"""Qdrant against pgvector at 200,000, 500,000 and 1 million chunks (#491). Runs in a Kaggle CPU
kernel.

The cases, targets and the switching rule are fixed in PREREG-491.md. Data, books, queries and the
Postgres setup come from the pgvector scale test (#418, `bench.py` and `bench_lib.py`), imported and
not copied. Both stores are measured in one session, one after the other.

Run: python compare.py --first postgres --qdrant-bin /tmp/qdrant/qdrant --out results
"""

from __future__ import annotations

import argparse
import asyncio
import os
import random
import subprocess
import sys
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from importlib.metadata import version
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import bench
import numpy as np
from bench import DIM, OWNER, Corpus, State, Stop, book_uuid, chunk_index, chunk_uuid, say
from bench_lib import (
    JUDGED_CASES,
    MAX_P95_MS,
    MID_BOOKS,
    Book,
    K,
    cpu_info,
    drop_overlong_words,
    kth_scores,
    layout,
    recall_from_kth,
    recall_one,
    rows_needed,
    scans_between,
    summarize,
)
from compare_lib import (
    ARMS,
    BASE_QPS,
    EF_CHOICES,
    HNSW_SQL,
    RATE_GRACE_S,
    RATES,
    choose_ef,
    highest_rate,
    rate_row,
    search_paths,
    split_books,
    split_held,
)
from driver import Drivers, make_engine
from processors import apart, halves

COLLECTION = "chunks"
TUNING_PER_BOOK = 5  # held-back queries of each book kept for tuning and warm-up
TUNING_QUERIES = 100  # per case and search effort
WARM_CALLS, WARM_QPS = 300, 20
WARM_DRIVERS = 200  # searches sent by the driver processes before the first rate, discarded
PROBE_CALLS = 100
BATCH, AT_ONCE = 500, 8  # points per upsert, upserts at the same time
F_EFS = (40, 100, 200)
ADDED_BOOKS = bench.ADDED_BOOKS


@dataclass
class Run:
    """What both arms share."""

    st: State
    corpus: Corpus  # measured queries only
    tuning: Corpus  # the same books with the tuning queries
    added_vec: np.ndarray
    added_text: list[str]
    books: list[Book]
    sessions: Any
    engine: Any
    sender_cpus: set[int]
    store_cpus: set[int]


# ---------------------------------------------------------------- memory, disk, processes


def store_pids() -> dict[str, list[int]]:
    out: dict[str, list[int]] = {"postgres": [], "qdrant": []}
    for pid in Path("/proc").iterdir():
        if pid.name.isdigit():
            try:
                name = (pid / "comm").read_text().strip()
            except OSError:  # the process ended meanwhile
                continue
            if name in out:
                out[name].append(int(pid.name))
    return out


def store_memory() -> dict[str, dict[str, int]]:
    """Memory per store in bytes. `Pss` shares a page between the processes that use it, so
    Postgres's cache is counted once. The file cache is not in here.

    The kernel shows these figures only to a process's own user (root in a container is not
    enough), so those of Postgres are read as `postgres`. No figure at all is an error."""
    out = {}
    for name, pids in store_pids().items():
        files = " ".join(f"/proc/{pid}/smaps_rollup" for pid in pids)
        command = f"cat {files} 2>/dev/null"
        if name == "postgres":
            command = f"su postgres -c '{command}'"
        p = subprocess.run(command, shell=True, capture_output=True, text=True) if pids else None
        out[name] = {"processes": len(pids), "anon": 0, "shared": 0}
        for line in p.stdout.splitlines() if p else []:
            key, _, rest = line.partition(":")
            if key in ("Pss_Anon", "Pss_Shmem"):
                out[name]["anon" if key == "Pss_Anon" else "shared"] += int(rest.split()[0]) * 1024
        if pids and not out[name]["anon"]:
            raise RuntimeError(f"the memory of {name} cannot be read")
    return out


class CpuClock:
    """Processor time since the start, in seconds: per store, of the whole machine, and of the
    processors `cpus`."""

    def __init__(self, cpus: set[int] = frozenset()) -> None:
        self.cpus = cpus
        self.start, self.t = self._read(), time.perf_counter()

    def _read(self) -> dict[str, float]:
        tick = os.sysconf("SC_CLK_TCK")
        out: dict[str, float] = {}
        for name, pids in store_pids().items():
            total = 0
            for pid in pids:
                try:
                    stat = Path(f"/proc/{pid}/stat").read_text()
                except OSError:
                    continue
                # utime, stime, and the same two of ended children.
                total += sum(int(v) for v in stat.rpartition(")")[2].split()[11:15])
            out[name] = total / tick
        lines = Path("/proc/stat").read_text().split("\n")
        cpu = [int(v) for v in lines[0].split()[1:9]]
        out["machine"] = (sum(cpu) - cpu[3] - cpu[4]) / tick  # without idle and waiting for disk
        for i in self.cpus:
            line = next(x for x in lines if x.startswith(f"cpu{i} "))
            cpu = [int(v) for v in line.split()[1:9]]
            out["cpus"] = out.get("cpus", 0) + (sum(cpu) - cpu[3] - cpu[4]) / tick
        return out

    def used(self, searches: int) -> dict[str, float]:
        """`..._ms`: per search. `machine_cores` and `store_cpus_busy`: processors in use, on
        average, of the whole machine and of those given to the stores."""
        now, wall = self._read(), time.perf_counter() - self.t
        ms = {
            f"{name}_ms": round((now[name] - self.start[name]) * 1000 / max(1, searches), 2)
            for name in ("postgres", "qdrant")
        }
        ms["machine_cores"] = round((now["machine"] - self.start["machine"]) / wall, 2)
        if self.cpus:
            ms["store_cpus_busy"] = round((now["cpus"] - self.start["cpus"]) / wall, 2)
        return ms


def file_cache(folder: str) -> int | None:
    """Bytes of the files under `folder` that are in the file cache; None if it cannot be read."""
    p = subprocess.run(
        f"find {folder} -type f -print0 | xargs -0 -r fincore --bytes --noheadings --raw -o RES",
        shell=True,
        capture_output=True,
        text=True,
    )
    values = [int(v) for v in p.stdout.split() if v.isdigit()]
    if not values:
        say(f"no file cache figure for {folder}: {p.stderr.strip()[:200]}")
    return sum(values) if values else None


def folder_bytes(folder: Path) -> int:
    return sum(f.stat().st_blocks * 512 for f in folder.rglob("*") if f.is_file())


def memory(r: Run, qdrant_root: str | None) -> dict:
    return {
        "available_bytes": bench.meminfo()["MemAvailable"],
        "stores": store_memory(),
        "postgres_file_cache": file_cache(r.st.args.pgdata),
        "qdrant_file_cache": file_cache(qdrant_root) if qdrant_root else None,
    }


async def connect():
    import asyncpg
    from pgvector.asyncpg import register_vector

    conn = await asyncpg.connect(bench.DSN)
    await register_vector(conn)
    return conn


async def fresh_postgres(r: Run) -> dict:
    """Restart Postgres so that its cache and memory hold this arm's work only."""
    await r.engine.dispose()
    if not r.st.args.no_setup:
        bench.sh("pg_ctlcluster 17 main restart")
    for _ in range(60):
        try:
            conn = await connect()
            break
        except Exception:  # still starting
            await asyncio.sleep(1)
    else:
        raise RuntimeError("Postgres did not come back after the restart")
    out = {"vacuum_analyze_s": await bench.timed(conn, "VACUUM (ANALYZE)")}
    await conn.close()
    return out


async def disk(conn) -> dict:
    out = {
        "table_bytes": await conn.fetchval("SELECT pg_table_size('chunks')"),
        "vectors_bytes": await conn.fetchval("SELECT sum(pg_column_size(embedding)) FROM chunks"),
    }
    for name in ("ix_chunks_embedding_hnsw", "ix_chunks_bm25"):
        out[name] = await conn.fetchval("SELECT pg_relation_size(to_regclass($1))", name)
    return out


async def idle(max_s: float = 120) -> float:
    """Wait until Postgres runs no search any more; cut searches may still be ending."""
    t = time.perf_counter()
    conn = await connect()
    try:
        while time.perf_counter() - t < max_s:
            busy = await conn.fetchval(
                "SELECT count(*) FROM pg_stat_activity WHERE backend_type = 'client backend'"
                " AND state <> 'idle' AND pid <> pg_backend_pid()"
            )
            if not busy:
                break
            await asyncio.sleep(0.5)
    finally:
        await conn.close()
    await asyncio.sleep(2)  # Qdrant shows no such count
    return round(time.perf_counter() - t, 1)


async def connections_opened() -> int:
    """How many connections this database has accepted so far."""
    conn = await connect()
    try:
        return await conn.fetchval(
            "SELECT sessions FROM pg_stat_database WHERE datname = current_database()"
        )
    finally:
        await conn.close()


# ---------------------------------------------------------------- measuring one arm

Paths = Callable[[], Awaitable[dict[str, int]]]
During = Callable[[str], Awaitable[None]]


async def rates(
    r: Run, drivers: Drivers, case: str, n_books: int, step: str, base_passed: bool
) -> dict:
    """The rate steps of one case, with the stores and the senders on separate processors."""
    with apart(store_pids, r.sender_cpus, r.store_cpus):
        out = await rate_steps(r, drivers, case, n_books, step, base_passed)
    # `apart` raises when a store does not get all processors back.
    return {**out, "processors_given_back": True}


async def rate_steps(
    r: Run, drivers: Drivers, case: str, n_books: int, step: str, base_passed: bool
) -> dict:
    a, rows = r.st.args, []
    limit_s = a.rate_seconds + RATE_GRACE_S
    # The drivers open their connections in a discarded step.
    warm = bench.make_specs(case, WARM_DRIVERS, random.Random(f"wd-{case}"), r.tuning, n_books)
    await drivers.step(warm, WARM_QPS, 60)
    opened = await connections_opened()
    for qps in RATES:
        bench.guard(r.st)
        planned = int(qps * a.rate_seconds)
        rng = random.Random(f"{a.seed}-rate-{case}-{qps}-{step}")
        specs = bench.make_specs(case, planned, rng, r.corpus, n_books)
        clock = CpuClock(r.store_cpus)
        done, cut, errors, shares = await drivers.step(specs, qps, limit_s)
        # The busiest driver counts: its searches are the ones that wait.
        row = rate_row(qps, planned, done, cut, errors, max(shares))
        row["cpu"] = {**clock.used(planned), "drivers": shares}
        row["wait_idle_s"] = await idle()
        before, opened = opened, await connections_opened()
        row["connections_opened"] = opened - before  # about 2 of them are the test's own
        rows.append(row)
        say(f"{step} {case} {qps}/s: p95 {row['p95_ms']} {row['holds']} cpu {row['cpu']}")
        if not row["holds"]:
            break
    return {**highest_rate(rows, base_passed), "rows": rows}


async def probe(r: Run, n_books: int) -> dict:
    """Where the processor time of one search goes (case B, one after the other). Smoke runs only:
    it tells whether the driver's own work hides the stores."""
    from app_search import LightSearcher

    from book_rag_api.retrieval import SqlChunkSearcher

    plain, light = SqlChunkSearcher(r.sessions), LightSearcher(r.sessions)
    specs = bench.make_specs("B", PROBE_CALLS, random.Random("probe"), r.tuning, n_books)
    out = {}
    for name, fn, field in (
        ("vector", plain.vector_search, "qvec"),
        ("vector_not_loaded", light.vector_search, "qvec"),
        ("keyword", plain.text_search, "qtext"),
    ):
        for warm in (True, False):
            clock, cpu, t = CpuClock(), time.process_time(), time.perf_counter()
            for spec in specs:
                value = getattr(spec, field)
                value = value if field == "qtext" else value.tolist()
                await fn([book_uuid(b) for b in spec.books], value, K, owner_id=OWNER)
            if not warm:
                out[name] = {
                    "wall_ms": round((time.perf_counter() - t) * 1000 / len(specs), 2),
                    "driver_ms": round((time.process_time() - cpu) * 1000 / len(specs), 2),
                    **clock.used(len(specs)),
                }
    say(f"probe {out}")
    return out


async def all_books(r: Run, search, step: str, total: int, efs: list[int]) -> dict:
    """Case F for Qdrant: every book, no filter; the same queries as `bench.case_f`."""
    c = r.corpus
    rng = random.Random(f"{r.st.args.seed}-F-{step}")
    queries = c.held_vec[[rng.randrange(len(c.held_vec)) for _ in range(r.st.args.n_queries)]]
    kth = kth_scores(c.vectors, [(0, total)], queries)
    out = {}
    for ef in efs:
        lat, rec, short = [], [], 0
        for q, kk in zip(queries, kth, strict=True):
            t = time.perf_counter()
            got = [chunk_index(u) for u in await search(q.tolist(), ef)]
            lat.append((time.perf_counter() - t) * 1000)
            short += len(got) < K
            rec.append(recall_from_kth(c.vectors, q, got, float(kk), n=total))
        out[f"ef_{ef}"] = {
            **summarize(lat, 0),
            "recall_mean": round(float(np.mean(rec)), 4),
            "recall_min": round(float(np.min(rec)), 4),
            "calls_with_too_few_rows": short,
        }
    return out


async def measure(
    r: Run,
    arm: str,
    searcher,
    ef: int | None,
    paths: Paths,
    n_books: int,
    step: str,
    res: dict,
) -> None:
    drivers = Drivers(r.sender_cpus, arm, ef, COLLECTION, r.st.args.sender_overflow)
    try:
        await measure_with(r, arm, searcher, drivers, paths, n_books, step, res)
    finally:
        drivers.close()


async def measure_with(
    r: Run,
    arm: str,
    searcher,
    drivers: Drivers,
    paths: Paths,
    n_books: int,
    step: str,
    res: dict,
    during: During | None = None,
) -> None:
    """The judged cases, the rate steps and case D. Fills `res` as it goes, so a stop keeps it."""
    await judged_cases(r, arm, searcher, drivers, paths, n_books, step, res, during)
    a, c = r.st.args, r.corpus
    bench.guard(r.st)
    specs = bench.make_specs("D", a.n_queries, random.Random(f"{a.seed}-D-{step}"), c, 0)
    before = await paths()
    calls = await bench.sequential(searcher, specs)
    res["D"] = {
        **bench.seq_report(calls),
        "paths": scans_between(before, await paths()),
        **bench.recall_report(c, specs, calls),
    }
    bench.save(r.st)


async def judged_cases(
    r: Run,
    arm: str,
    searcher,
    drivers: Drivers,
    paths: Paths,
    n_books: int,
    step: str,
    res: dict,
    during: During | None = None,
) -> None:
    """Cases A to C at the judged rate, each followed by its rate steps.

    `during` gets the case and runs next to its judged searches, not next to the rate steps (#561).
    """
    a, c = r.st.args, r.corpus
    res["cases"], res["rates"] = {}, {}
    for case in JUDGED_CASES:
        bench.guard(r.st)
        warm = bench.make_specs(case, WARM_CALLS, random.Random(f"w-{case}"), r.tuning, n_books)
        await bench.run_rate(searcher, warm, WARM_QPS)  # discarded
        n = int(a.seconds * a.qps)
        specs = bench.make_specs(case, n, random.Random(f"{a.seed}-{case}-{step}"), c, n_books)
        say(f"{step} {arm} case {case}: {n} calls at {a.qps}/s")
        before = await paths()
        clock, cpu, t = CpuClock(), time.process_time(), time.perf_counter()
        beside = asyncio.create_task(during(case)) if during else None
        calls = await bench.run_rate(searcher, specs, a.qps)
        if beside is not None:
            await beside
        share = (time.process_time() - cpu) / (time.perf_counter() - t)
        used_cpu = clock.used(n)
        used = scans_between(before, await paths())
        bench.save_latencies(r.st, f"{step}-{arm}-{case}", calls)
        row = {"n_calls": n, **bench.latency_report(calls), "paths": used}
        row["driver_cpu"], row["cpu"] = round(share, 3), used_cpu
        row.update(bench.recall_report(c, specs, calls))
        res["cases"][case] = row
        bench.save(r.st)
        errors = row["vec"]["errors"] + row["kw"]["errors"]
        passed = row["total"]["p95_ms"] <= MAX_P95_MS and not errors
        res["rates"][case] = await rates(r, drivers, case, n_books, step, passed)
        bench.save(r.st)


class Added:
    """Books that no query knows, written while the store is live."""

    def __init__(self, r: Run) -> None:
        self.r = r
        self.size = len(r.added_vec) // ADDED_BOOKS

    def rows(self, b: int) -> tuple[uuid.UUID, list[uuid.UUID], np.ndarray]:
        lo = b * self.size
        first = self.r.books[-1].end
        ids = [chunk_uuid(first + i) for i in range(lo, lo + self.size)]
        return book_uuid(len(self.r.books) + b), ids, self.r.added_vec[lo : lo + self.size]

    async def write_postgres(self, conn, b: int) -> None:
        book, ids, vectors = self.rows(b)
        lo = b * self.size
        async with conn.transaction():
            await conn.execute(
                "INSERT INTO books (id, owner_id, title) VALUES ($1, $2, 'added')", book, OWNER
            )
            await conn.copy_records_to_table(
                "chunks",
                columns=["id", "book_id", "ordinal", "text", "page", "embedding"],
                records=[
                    (u, book, i, self.r.added_text[lo + i], i, vectors[i])
                    for i, u in enumerate(ids)
                ],
            )

    async def until_found(self, searcher, b: int) -> None:
        book, ids, vectors = self.rows(b)
        for _ in range(600):
            rows = await searcher.vector_search([book], vectors[-1].tolist(), K, owner_id=OWNER)
            if ids[-1] in {row.id for row in rows}:
                return
            await asyncio.sleep(0.1)
        raise RuntimeError("an added book was not found within 60 s")

    async def drop(self, conn, b: int) -> None:
        await conn.execute("DELETE FROM books WHERE id = $1", self.rows(b)[0])  # chunks cascade


async def add_books(r: Run, searcher, index) -> dict:
    """Seconds from the first write of a new book until a search finds it."""
    added, conn, times = Added(r), await connect(), []
    for b in range(ADDED_BOOKS):
        t = time.perf_counter()
        await added.write_postgres(conn, b)
        in_postgres = time.perf_counter() - t
        if index is not None:
            book, ids, vectors = added.rows(b)
            await upsert_all(index, ids, [book] * len(ids), vectors)
        await added.until_found(searcher, b)
        times.append(
            {"postgres_s": round(in_postgres, 3), "found_s": round(time.perf_counter() - t, 3)}
        )
        if index is not None:
            await index.delete_book(added.rows(b)[0])
        await added.drop(conn, b)
    await conn.close()
    return {"chunks_per_book": added.size, "books": times}


# ---------------------------------------------------------------- the Postgres arm


async def postgres_arm(r: Run, n_books: int, step: str, total: int, res: dict) -> None:
    from app_search import LightSearcher

    res.update(await fresh_postgres(r))
    conn = await connect()
    res["build"] = {"hnsw_s": await bench.timed(conn, HNSW_SQL)}
    res["disk"] = await disk(conn)
    res["memory_loaded"] = memory(r, None)
    bench.save(r.st)
    searcher = LightSearcher(r.sessions)
    if r.st.args.probe:
        res["probe"] = await probe(r, n_books)
    await measure(r, "postgres", searcher, None, bench.scan_counts, n_books, step, res)
    res["F"] = await bench.case_f(r.st, r.corpus, r.sessions, f"{step}", total)
    res["memory_after"] = memory(r, None)
    bench.save(r.st)
    res["add_book"] = await add_books(r, searcher, None)
    await conn.execute("DROP INDEX ix_chunks_embedding_hnsw")
    await conn.close()


# ---------------------------------------------------------------- the Qdrant arm


async def upsert_all(index, ids, books, vectors: np.ndarray, batch: int = BATCH) -> None:
    """Every point in batches, `AT_ONCE` at a time; each batch is confirmed before it counts."""
    starts = iter(range(0, len(ids), batch))

    async def worker() -> None:
        for s in starts:
            e = s + batch
            await index.upsert(books[s:e], ids[s:e], vectors[s:e].tolist())

    async with asyncio.TaskGroup() as group:
        for _ in range(AT_ONCE):
            group.create_task(worker())


async def qdrant_paths() -> dict[str, int]:
    from qdrant_arm import telemetry

    return {**await bench.scan_counts(), **search_paths(await asyncio.to_thread(telemetry))}


async def tune(r: Run, index, n_books: int) -> dict:
    """The search effort for this size, on queries that no measured case uses."""
    recalls: dict[int, dict[str, float]] = {}
    for ef in EF_CHOICES:
        index.ef, recalls[ef] = ef, {}
        for case in JUDGED_CASES:
            rng = random.Random(f"tune-{case}")
            scores = []
            for spec in bench.make_specs(case, TUNING_QUERIES, rng, r.tuning, n_books):
                ids = await index.search([book_uuid(b) for b in spec.books], spec.qvec.tolist(), K)
                scores.append(
                    recall_one(
                        r.tuning.vectors,
                        bench.ranges_of(r.tuning, spec.books),
                        spec.qvec,
                        [chunk_index(u) for u in ids],
                    )
                )
            recalls[ef][case] = round(float(np.mean(scores)), 4)
        if choose_ef(recalls)[1]:
            break
    index.ef, reached = choose_ef(recalls)
    return {"recalls": recalls, "hnsw_ef": index.ef, "reached": reached}


def make_client():
    from qdrant_arm import URL
    from qdrant_client import AsyncQdrantClient

    return AsyncQdrantClient(url=URL, prefer_grpc=True, timeout=120)


async def qdrant_arm(
    r: Run, n_books: int, step: str, total: int, res: dict, consistency: dict | None
) -> None:
    from qdrant_arm import QdrantIndex, QdrantSearcher, QdrantServer

    a, c = r.st.args, r.corpus
    res.update(await fresh_postgres(r))
    server = QdrantServer(a.qdrant_bin, a.qdrant_root, Path(a.out) / f"qdrant-{a.tag}.log")
    server.wipe()
    res["start_s"] = server.start()
    client = make_client()
    try:
        index = QdrantIndex(client, COLLECTION, DIM)
        await index.create()
        t = time.perf_counter()
        ids = [chunk_uuid(i) for i in range(total)]
        owners = [book_uuid(int(b)) for b in c.book_of[:total]]
        await upsert_all(index, ids, owners, c.vectors[:total])
        load_s = time.perf_counter() - t
        res["index"] = await index.wait_indexed()
        res["build"] = {
            "load_s": round(load_s, 1),
            "load_and_index_s": round(time.perf_counter() - t, 1),
        }
        conn = await connect()
        res["disk"] = {**await disk(conn), "qdrant_bytes": folder_bytes(server.storage)}
        await conn.close()
        res["memory_loaded"] = memory(r, a.qdrant_root)
        bench.save(r.st)
        res["tuning"] = await tune(r, index, n_books)
        say(f"{step} qdrant tuning {res['tuning']}")
        searcher = QdrantSearcher(index, r.sessions)
        await measure(r, "qdrant", searcher, index.ef, qdrant_paths, n_books, step, res)

        chosen = index.ef

        async def everywhere(vector: list[float], ef: int) -> list[uuid.UUID]:
            index.ef = ef
            return await index.search(None, vector, K)

        res["F"] = await all_books(r, everywhere, step, total, sorted({*F_EFS, chosen}))
        index.ef = chosen
        res["memory_after"] = memory(r, a.qdrant_root)
        bench.save(r.st)
        res["add_book"] = await add_books(r, searcher, index)
        bench.save(r.st)
        if consistency is not None:
            await client.close()
            client = await in_step(r, server, client, consistency)
    finally:
        await client.close()
        server.stop()
        server.wipe()


async def postgres_ids(conn) -> set[uuid.UUID]:
    return {uuid.UUID(str(row["id"])) for row in await conn.fetch("SELECT id FROM chunks")}


async def differences(conn, index) -> dict:
    mine, theirs = await postgres_ids(conn), await index.all_ids()
    return {
        "missing_in_qdrant": len(mine - theirs),
        "only_in_qdrant": len(theirs - mine),
        "equal": mine == theirs,
    }


async def in_step(r: Run, server, client, out: dict):
    """Keeping two stores in step: a crash in the middle of a book, repeats, a delete, a rebuild."""
    from qdrant_arm import QdrantIndex

    added, conn = Added(r), await connect()
    book, ids, vectors = added.rows(0)
    owners = [book] * len(ids)
    client = make_client()
    index = QdrantIndex(client, COLLECTION, DIM)
    out["before"] = await differences(conn, index)
    await added.write_postgres(conn, 0)

    # Ten writes, one after the other; the process is killed while the sixth is on its way.
    part = max(1, len(ids) // 10)
    confirmed: set[uuid.UUID] = set()
    for n in range(5):
        s = slice(n * part, (n + 1) * part)
        await index.upsert(owners[s], ids[s], vectors[s].tolist())
        confirmed |= set(ids[s])
    s = slice(5 * part, None)
    last = asyncio.create_task(index.upsert(owners[s], ids[s], vectors[s].tolist()))
    await asyncio.sleep(0.005)
    server.kill()
    out["write_failed"] = isinstance(
        (await asyncio.gather(last, return_exceptions=True))[0], Exception
    )
    await client.close()
    out["restart_s"] = server.start()
    client = make_client()
    index = QdrantIndex(client, COLLECTION, DIM)
    out["confirmed_but_lost"] = len(confirmed - await index.all_ids())
    out["after_crash"] = await differences(conn, index)
    await upsert_all(index, ids, owners, vectors)
    out["after_repeat"] = await differences(conn, index)
    await upsert_all(index, ids, owners, vectors)
    out["after_second_ingest"] = await differences(conn, index)
    await index.delete_book(book)
    await added.drop(conn, 0)
    out["after_delete"] = await differences(conn, index)
    bench.save(r.st)

    # Rebuild from Postgres alone.
    t = time.perf_counter()
    await client.delete_collection(COLLECTION)
    await index.create()
    async with conn.transaction():
        cursor = await conn.cursor("SELECT id, book_id, embedding FROM chunks")
        while rows := await cursor.fetch(BATCH * AT_ONCE):
            await upsert_all(
                index,
                [row["id"] for row in rows],
                [row["book_id"] for row in rows],
                np.stack([row["embedding"].to_numpy() for row in rows]),
            )
    out["rebuild_load_s"] = round(time.perf_counter() - t, 1)
    await index.wait_indexed()
    out["rebuild_s"] = round(time.perf_counter() - t, 1)
    out["after_rebuild"] = await differences(conn, index)
    await conn.close()
    repaired = ("before", "after_repeat", "after_second_ingest", "after_delete", "after_rebuild")
    out["in_step"] = all(out[name]["equal"] for name in repaired)
    bench.save(r.st)
    return client


# ---------------------------------------------------------------- main


def load_corpus(st: State, n_small: int) -> tuple[list, Any, np.ndarray, list[str]]:
    """(books, corpus, vectors and texts of the books added later)."""
    a = st.args
    books = layout(a.small_size, n_small, a.held_small)
    need = rows_needed(books)
    t = time.time()
    stream, texts = bench.read_stream(need + ADDED_BOOKS * a.small_size, a.cutoff)
    st.results["timings"]["download_read_s"] = round(time.time() - t, 1)
    cleaned = [drop_overlong_words(x) for x in texts]  # as `run` of the scale test does
    st.results["texts_with_overlong_words"] = sum(
        x != y for x, y in zip(texts, cleaned, strict=True)
    )
    texts = cleaned
    corpus = bench.build_corpus(stream, texts, books)
    added_vec, added_text = stream[need:].copy(), texts[need:]
    return books, corpus, added_vec, added_text


APP_EF = 256  # the search effort of the app (HNSW_EF in vector_index.py)
TINY_PARTS = 4


async def probe_case(index, case: str, corpus: Corpus, n_books: int) -> dict:
    """Recall, cost and search path of one case at the settings `index` has now."""
    from qdrant_arm import telemetry

    kind, many, rng = case[0], int(case[1:] or 10), random.Random(f"probe-{case}")
    make = "B" if kind in "TM" else kind
    specs = bench.make_specs(make, TUNING_QUERIES, rng, corpus, n_books)
    if many > 10:  # case B with more books of the same kind
        small = [b.index for b in corpus.books[:n_books] if b.kind == "small"]
        for spec in specs:
            others = [b for b in small if b not in spec.books]
            spec.books.extend(rng.sample(others, many - len(spec.books)))
    scores = []
    paths = search_paths(await asyncio.to_thread(telemetry))
    for spec in specs:
        ids = await index.search([book_uuid(b) for b in spec.books], spec.qvec.tolist(), K)
        ranges = bench.ranges_of(corpus, spec.books)
        scores.append(recall_one(corpus.vectors, ranges, spec.qvec, [chunk_index(u) for u in ids]))
    after = search_paths(await asyncio.to_thread(telemetry))
    clock, t = CpuClock(), time.perf_counter()
    for spec in specs:
        await index.search([book_uuid(b) for b in spec.books], spec.qvec.tolist(), K)
    wall, used = time.perf_counter() - t, clock.used(len(specs))
    # The app has to know how many chunks a search covers before it chooses the exact comparison.
    clock, t = CpuClock(), time.perf_counter()
    counts = [await index.estimate([book_uuid(b) for b in spec.books]) for spec in specs]
    return {
        "chunks": sum(e - s for s, e in bench.ranges_of(corpus, specs[0].books)),
        "recall_mean": round(float(np.mean(scores)), 4),
        "recall_min": round(min(scores), 4),
        "wall_ms": round(wall * 1000 / len(specs), 2),
        **used,
        "count": {
            "min": min(counts),
            "max": max(counts),
            "wall_ms": round((time.perf_counter() - t) * 1000 / len(specs), 2),
            **clock.used(len(specs)),
        },
        "paths": {k: n - paths.get(k, 0) for k, n in after.items() if n != paths.get(k, 0)},
    }


async def probe_settings(st: State) -> None:
    """Which Qdrant settings find the chunks of cases A, B and C at the real sizes, and at what
    processor time. Tuning queries only, no Postgres: it chooses the settings of the full runs.

    With `--probe-tiny` the last books of the last step are cut in four, and there are more
    cases (#561): T, those; M, normal books; D, the one big book. T100 is 100 books.
    """
    from qdrant_arm import QdrantIndex, QdrantServer

    a = st.args
    steps = [int(x) for x in a.steps.split(",")]
    if a.probe_tiny and len(steps) > 1:
        raise SystemExit("--probe-tiny needs a single step")
    books, corpus, _, _ = load_corpus(st, steps[-1])
    tuning, _ = split_held(corpus.held_by_book, TUNING_PER_BOOK)
    cases = {case: replace(corpus, held_by_book=tuning) for case in JUDGED_CASES}
    if a.probe_tiny:
        books, parent = split_books(books, a.probe_tiny, TINY_PARTS)
        for b in books[-len(parent) :]:
            corpus.book_of[b.start : b.end] = b.index
        held = {**tuning, **{b: tuning[p] for b, p in parent.items()}}
        cut = replace(corpus, books=books, held_by_book=held)
        # `make_specs` draws case B from the "small" books, so here the tiny ones carry that name.
        renamed = [replace(b, kind="small" if b.kind == "tiny" else "other") for b in books]
        only_tiny = replace(cut, books=renamed)
        cases = {x: only_tiny if x[0] == "T" else cut for x in a.probe_cases.split(",")}
    r: Any = SimpleNamespace(tuning=cut if a.probe_tiny else cases["B"])
    server = QdrantServer(a.qdrant_bin, a.qdrant_root, Path(a.out) / f"qdrant-{a.tag}.log")
    for n_small in steps:
        n_books = len(books) if a.probe_tiny else MID_BOOKS + 1 + n_small
        total = books[n_books - 1].end
        for kb in [None if x == "default" else int(x) for x in a.probe_kb.split(",")]:
            bench.guard(st)
            server.wipe()
            server.start()
            client = make_client()
            try:
                index = QdrantIndex(client, COLLECTION, DIM)
                index.full_scan_kb = kb
                await index.create()
                t = time.perf_counter()
                ids = [chunk_uuid(i) for i in range(total)]
                owners = [book_uuid(int(b)) for b in corpus.book_of[:total]]
                await upsert_all(index, ids, owners, corpus.vectors[:total])
                info = await index.wait_indexed()
                out = {
                    "segments": info["segments"],
                    "build_s": round(time.perf_counter() - t, 1),
                    "disk_bytes": folder_bytes(server.storage),
                }
                st.results["steps"][f"{total}-{kb}"] = out
                for mode in a.probe_modes.split(","):
                    index.acorn, index.exact = mode == "acorn", mode == "exact"
                    row = {} if index.exact else await tune(r, index, n_books)
                    index.ef = APP_EF
                    for case, c in cases.items():
                        row[case] = await probe_case(index, case, c, n_books)
                    out[mode] = row
                    say(f"{total} full_scan_kb {kb} {mode}: {row}")
                    bench.save(st)
            finally:
                await client.close()
                server.stop()
    server.wipe()


async def run(st: State) -> None:
    from sqlalchemy.ext.asyncio import async_sessionmaker

    a = st.args
    steps = [int(x) for x in a.steps.split(",")]
    senders, stores = halves()
    st.results["processors"] = {"senders": sorted(senders), "stores": sorted(stores)}
    say(f"processors {st.results['processors']}")
    books, corpus, added_vec, added_text = load_corpus(st, steps[-1])
    tuning, measured = split_held(corpus.held_by_book, TUNING_PER_BOOK)
    engine = make_engine(30, 60)
    r = Run(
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
    admin = await connect()
    installed = {
        name: await admin.fetchval("SELECT extversion FROM pg_extension WHERE extname = $1", name)
        for name in bench.APP_VERSIONS
    }
    st.results["extensions"] = installed
    if installed != bench.APP_VERSIONS:
        raise SystemExit(f"installed {installed}, but the app ships {bench.APP_VERSIONS}")
    bm25_sql = await bench.bm25_index_sql(admin)
    await admin.close()
    order = (a.first, *(arm for arm in ARMS if arm != a.first))
    done = 0
    for si, n_small in enumerate(steps):
        bench.guard(st)
        n_books = MID_BOOKS + 1 + n_small
        total = books[n_books - 1].end
        step = str(total)
        res: dict = {"books": n_books, "chunks": total}
        st.results["steps"][step] = res
        say(f"=== {step} chunks, {n_books} books ===")
        admin = await connect()
        for name in ("ix_chunks_embedding_hnsw", "ix_chunks_bm25"):
            await admin.execute(f"DROP INDEX IF EXISTS {name}")
        res["copy_s"] = round(await bench.copy_step(corpus, books[done:n_books]), 1)
        res["vacuum_full_s"] = await bench.timed(admin, "VACUUM FULL chunks")
        res["bm25_s"] = await bench.timed(admin, bm25_sql)
        # A new index starts without this setting of migration 0009, which keeps planning short.
        await admin.execute("ALTER INDEX ix_chunks_bm25 ALTER COLUMN 1 SET STATISTICS 0")
        await admin.close()
        bench.save(st)
        for arm in order:
            bench.guard(st)
            t = time.time()
            res[arm] = {}
            if arm == "postgres":
                await postgres_arm(r, n_books, step, total, res[arm])
            else:
                consistency = st.results.setdefault("consistency", {}) if si == 0 else None
                await qdrant_arm(r, n_books, step, total, res[arm], consistency)
            res[arm]["arm_s"] = round(time.time() - t, 1)
            bench.save(st)
        done = n_books
    await engine.dispose()


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--small-size", type=int, default=1000)
    p.add_argument("--steps", default="75,375,875", help="normal books per step")
    p.add_argument("--first", choices=ARMS, default="postgres", help="the store measured first")
    p.add_argument("--seconds", type=float, default=300, help="length of the run at 5/s, per case")
    p.add_argument("--rate-seconds", type=float, default=30)
    p.add_argument("--qps", type=float, default=BASE_QPS)
    p.add_argument("--n-queries", type=int, default=200)
    p.add_argument("--held-small", type=int, default=20)
    p.add_argument("--cutoff", type=int, default=200)
    p.add_argument("--max-hours", type=float, default=10)
    p.add_argument("--seed", default="418")
    p.add_argument("--tag", default="run")
    p.add_argument("--out", default="results")
    p.add_argument("--pgdata", default="/tmp/pgdata")
    p.add_argument("--qdrant-bin", required=True)
    p.add_argument("--qdrant-root", default="/tmp/qdrant-data")
    p.add_argument("--probe", action="store_true", help="where the processor time goes")
    p.add_argument(
        "--sender-overflow",
        type=int,
        default=0,
        help="connections the senders open on demand and close after use, of 90 in all",
    )
    p.add_argument("--qdrant-probe", action="store_true", help="only `probe_settings`")
    p.add_argument("--probe-kb", default="default,500", help="its full_scan_threshold values")
    p.add_argument("--probe-cases", default="A,B,C,T10,M100,D", help="with --probe-tiny")
    p.add_argument("--probe-modes", default="plain,acorn,exact")
    p.add_argument("--probe-tiny", type=int, default=0, help="books it cuts in four (case T)")
    p.add_argument("--no-setup", action="store_true", help="Postgres is already running")
    args = p.parse_args()
    st = State(args, time.time(), {"args": vars(args), "timings": {}, "steps": {}})
    st.results["versions"] = {
        k: version(k) for k in ("numpy", "sqlalchemy", "asyncpg", "pgvector", "qdrant-client")
    }
    st.results["qdrant"] = subprocess.run(
        [args.qdrant_bin, "--version"], capture_output=True, text=True
    ).stdout.strip()
    st.results["python"] = sys.version
    st.results["machine"] = {
        "cores": os.cpu_count(),
        **cpu_info(),
        "mem_total": bench.meminfo()["MemTotal"],
    }
    Path(args.out).mkdir(parents=True, exist_ok=True)
    try:
        if args.qdrant_probe:
            # No Postgres here, but `guard` reads the free space of its folder.
            Path(args.pgdata).mkdir(parents=True, exist_ok=True)
            asyncio.run(probe_settings(st))
            st.results["finished"] = True
            return
        if not args.no_setup:
            st.results["postgres_settings"] = bench.setup_postgres(args)
        from alembic import command
        from alembic.config import Config

        cfg = Config(str(bench.ALEMBIC_INI))
        cfg.set_main_option("sqlalchemy.url", bench.ASYNC_DSN)
        command.upgrade(cfg, "head")
        asyncio.run(run(st))
        st.results["finished"] = True
    except Stop as exc:
        st.results["stopped"] = str(exc)
        say("STOPPED:", exc)
    finally:
        st.results["total_s"] = round(time.time() - st.started, 1)
        bench.save(st)


if __name__ == "__main__":
    main()
