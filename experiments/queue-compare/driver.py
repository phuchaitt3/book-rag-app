"""Runs inside the driver container: one subcommand per part of the comparison (#419).

`run.py` on the host calls these; every measured part appends one JSON line to `results/`.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

import psycopg
import stats
from queues import (
    CONCURRENCY,
    DATABASE_URL,
    QUEUE_DATABASE_URL,
    QUEUES,
    REDIS_URL,
    worker_main,
)

WORKERS = 2
DRAIN_S = 6.0  # how long after the last planned send a step still waits; over the 5 s limit
BOOKS, CHUNKS_PER_BOOK = 50, 400
OWNER = "bench"
VOCABULARY = [f"tu{i}" for i in range(5000)]
PROBE_RATE = 5
TICKS = os.sysconf("SC_CLK_TCK")


# ---------------------------------------------------------------- processes and counters


def spawn(*args: str) -> subprocess.Popen[bytes]:
    return subprocess.Popen([sys.executable, __file__, *args])


def start_workers(
    queue: str, folder: Path, options: dict[str, Any], count: int = WORKERS
) -> list[subprocess.Popen[bytes]]:
    first = len(list(folder.glob("worker-*.jsonl")))
    procs = []
    for i in range(first, first + count):
        log = folder / f"worker-{i}.jsonl"
        log.touch()
        procs.append(spawn("worker", queue, str(log), json.dumps(options)))
    return procs


def kill(procs: list[subprocess.Popen[bytes]]) -> None:
    for p in procs:
        p.send_signal(signal.SIGKILL)
    for p in procs:
        p.wait()


class Rows:
    """Reads the worker logs as they grow, so polling does not reread them."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.offsets: dict[Path, int] = {}
        self.rows: list[dict[str, Any]] = []

    def read(self) -> list[dict[str, Any]]:
        for path in sorted(self.folder.glob("worker-*.jsonl")):
            with path.open("rb") as f:
                f.seek(self.offsets.get(path, 0))
                data = f.read()
            complete = data.rfind(b"\n") + 1
            self.offsets[path] = self.offsets.get(path, 0) + complete
            new = [json.loads(line) for line in data[:complete].splitlines()]
            self.rows += [r | {"worker": path.stem} for r in new]
        return self.rows

    def wait(self, done: Any, timeout: float, every: float = 0.5) -> bool:
        end = time.time() + timeout
        while time.time() < end:
            if done(self.read()):
                return True
            time.sleep(every)
        return bool(done(self.read()))


def cpu_of(pid: int) -> float:
    try:
        fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    except FileNotFoundError:
        return 0.0
    return (int(fields[11]) + int(fields[12])) / TICKS


def cgroup_cpu(text: str) -> float:
    return int(text.split("usage_usec ")[1].split()[0]) / 1e6


def cpu_snapshot(pids: dict[str, int]) -> dict[str, float]:
    """CPU seconds so far of each container and of each driver process."""
    import redis

    servers = {}
    for name, url in (("db", DATABASE_URL), ("queue_db", QUEUE_DATABASE_URL)):
        with psycopg.connect(url) as conn:
            row = conn.execute("SELECT pg_read_file('/sys/fs/cgroup/cpu.stat')").fetchone()
        assert row is not None
        servers[name] = cgroup_cpu(row[0])
    with redis.Redis.from_url(REDIS_URL) as r:
        info: Any = r.info("cpu")
    out = {
        "t": time.time(),
        **servers,
        "redis": info["used_cpu_sys"] + info["used_cpu_user"],
        "driver": cgroup_cpu(Path("/sys/fs/cgroup/cpu.stat").read_text()),
    }
    return out | {name: cpu_of(pid) for name, pid in pids.items()}


def cpu_share(a: dict[str, float], b: dict[str, float]) -> dict[str, float]:
    """Processors used between two snapshots; 1.0 is one full processor."""
    wall = b["t"] - a["t"]
    return {k: round((b[k] - a[k]) / wall, 3) for k in a if k != "t"}


def table_size(url: str) -> dict[str, int]:
    with psycopg.connect(url) as conn:
        row = conn.execute(
            "SELECT pg_total_relation_size('procrastinate_jobs'),"
            " pg_total_relation_size('procrastinate_events'),"
            " (SELECT count(*) FROM procrastinate_jobs)"
        ).fetchone()
    assert row is not None
    return {"jobs_bytes": row[0], "events_bytes": row[1], "job_rows": row[2]}


def save(path: str, row: dict[str, Any]) -> None:
    with open(path, "a") as f:
        f.write(json.dumps(row) + "\n")
    print(json.dumps(row), flush=True)


# ---------------------------------------------------------------- setup


def setup() -> None:
    subprocess.run(["alembic", "upgrade", "head"], cwd="/app/apps/api", check=True)

    async def queue_schema(name: str) -> None:
        queue = QUEUES[name]()
        await queue.open()
        await queue.app.schema_manager.apply_schema_async()
        await queue.close()

    for name in ("postgres", "postgres-own-db"):
        with psycopg.connect(QUEUES[name].url) as conn:
            row = conn.execute("SELECT to_regclass('procrastinate_jobs')").fetchone()
        if row == (None,):
            asyncio.run(queue_schema(name))
    with psycopg.connect(DATABASE_URL, autocommit=True) as conn:
        row = conn.execute("SELECT count(*) FROM chunks").fetchone()
        if row == (BOOKS * CHUNKS_PER_BOOK,):
            return
        seed(conn)


def seed(conn: psycopg.Connection) -> None:
    import numpy as np

    rng = np.random.default_rng(419)
    names = ("ix_chunks_embedding_hnsw", "ix_chunks_bm25")
    definitions = conn.execute(
        "SELECT indexdef FROM pg_indexes WHERE indexname = ANY(%s)", (list(names),)
    ).fetchall()
    assert len(definitions) == len(names)
    for name in names:
        conn.execute(f"DROP INDEX {name}")
    conn.execute("TRUNCATE books CASCADE")
    books = [uuid.UUID(bytes=rng.bytes(16)) for _ in range(BOOKS)]
    with conn.cursor() as cur:
        with cur.copy("COPY books (id, owner_id, title) FROM STDIN") as copy:
            for i, book in enumerate(books):
                copy.write_row((book, OWNER, f"Book {i}"))
        with cur.copy(
            "COPY chunks (id, book_id, ordinal, text, page, embedding) FROM STDIN"
        ) as copy:
            for book in books:
                vectors = rng.standard_normal((CHUNKS_PER_BOOK, 1024))
                words = rng.integers(0, len(VOCABULARY), (CHUNKS_PER_BOOK, 120))
                for i in range(CHUNKS_PER_BOOK):
                    vector = "[" + ",".join(f"{v:.5f}" for v in vectors[i]) + "]"
                    text = " ".join(VOCABULARY[w] for w in words[i])
                    copy.write_row((uuid.uuid4(), book, i, text, i // 3 + 1, vector))
    conn.execute("SET maintenance_work_mem = '256MB'")
    conn.execute("SET max_parallel_maintenance_workers = 0")
    for (definition,) in definitions:
        conn.execute(definition)
    conn.execute("VACUUM ANALYZE books, chunks")


def add_history(url: str, jobs: int) -> None:
    """Finished jobs with the three event rows the library writes for each."""
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute(
            "INSERT INTO procrastinate_jobs (queue_name, task_name, lock, args, status, attempts)"
            " SELECT 'default', 'job', gen_random_uuid()::text,"
            " jsonb_build_object('job', -i, 'book', gen_random_uuid(), 'planned', 0.0,"
            " 'seconds', 0.01), 'succeeded', 1 FROM generate_series(1, %s) i",
            (jobs,),
        )
        conn.execute(
            "INSERT INTO procrastinate_events (job_id, type)"
            " SELECT id, t::procrastinate_job_event_type FROM procrastinate_jobs,"
            " unnest(ARRAY['deferred', 'started', 'succeeded']) t WHERE status = 'succeeded'"
        )
        conn.execute("VACUUM ANALYZE procrastinate_jobs, procrastinate_events")
        conn.execute("CHECKPOINT")


async def reset(queue_name: str) -> None:
    queue = QUEUES[queue_name]()
    await queue.open()
    await queue.reset()
    await queue.close()


# ---------------------------------------------------------------- load


async def produce(queue_name: str, rate: float, seconds: float, start: float, out: str) -> None:
    """Send at fixed times, whatever the queue does; sends not done in time are given up."""
    queue = QUEUES[queue_name]()
    await queue.open()
    n = round(rate * seconds)
    late: list[float] = []
    took: list[float] = []

    async def send(i: int, due: float) -> None:
        begin = time.time()
        late.append(begin - due)
        await queue.send(i, str(uuid.uuid4()), due, 0.01)
        took.append(time.time() - begin)

    tasks = []
    for i in range(n):
        due = start + i / rate
        while (pause := due - time.time()) > 0:  # noqa: ASYNC110
            await asyncio.sleep(pause)
        tasks.append(asyncio.create_task(send(i, due)))
        if i % 20 == 0:
            await asyncio.sleep(0)  # a producer that is behind must still let sends finish
    left = start + n / rate + DRAIN_S - time.time()
    _, pending = await asyncio.wait(tasks, timeout=max(left, 0.1))
    for t in pending:
        t.cancel()
    results = await asyncio.gather(*tasks, return_exceptions=True)
    errors = [
        repr(r)[:200]
        for r in results
        if isinstance(r, Exception) and not isinstance(r, asyncio.CancelledError)
    ]
    summary = {
        "sent": len(took),
        "send_late_s": stats.summary(late),
        "send_s": stats.summary(took),
        "errors": len(errors),
        "error": errors[0] if errors else None,
    }
    Path(out).write_text(json.dumps(summary))  # noqa: ASYNC240
    await asyncio.wait_for(queue.close(), 10)


async def probe(seconds: float, start: float, out: str) -> None:
    """The app's own vector and keyword search, together, at a fixed rate."""
    import numpy as np
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import async_sessionmaker

    from book_rag_api.db import create_engine
    from book_rag_api.retrieval import SqlChunkSearcher

    engine = create_engine(DATABASE_URL)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with sessions() as session:
        books = list(await session.scalars(text("SELECT id FROM books ORDER BY id")))
    searcher = SqlChunkSearcher(sessions)
    rng = np.random.default_rng(7)
    n = round(seconds * PROBE_RATE)
    requests = [
        (
            books[int(rng.integers(len(books)))],
            rng.standard_normal(1024).tolist(),
            " ".join(VOCABULARY[w] for w in rng.integers(0, len(VOCABULARY), 6)),
        )
        for _ in range(n + 10)
    ]
    took: list[float] = []
    late: list[float] = []
    empty = 0

    async def search(i: int, due: float | None) -> None:
        nonlocal empty
        book, vector, words = requests[i]
        begin = time.time()
        found = await asyncio.gather(
            searcher.vector_search([book], vector, 30, owner_id=OWNER),
            searcher.text_search([book], words, 30, owner_id=OWNER),
        )
        if due is not None:
            took.append(time.time() - due)
            late.append(begin - due)
            empty += not all(found)

    for i in range(10):
        await search(n + i, None)  # warm connections and caches
    tasks = []
    for i in range(n):
        due = start + i / PROBE_RATE
        await asyncio.sleep(max(due - time.time(), 0))
        tasks.append(asyncio.create_task(search(i, due)))
    await asyncio.gather(*tasks)
    # `late_s` is the driver's own delay before a search starts, part of `search_s`.
    row = {"search_s": stats.summary(took), "late_s": stats.summary(late), "empty": empty}
    Path(out).write_text(json.dumps(row))  # noqa: ASYNC240
    await engine.dispose()


def baseline(seconds: float, repeat: int, out: str) -> None:
    for _ in range(3):
        with tempfile.TemporaryDirectory() as tmp:
            start = time.time() + 6
            p = spawn("probe", str(seconds), str(start), f"{tmp}/probe.json")
            assert p.wait() == 0
            found = json.loads(Path(f"{tmp}/probe.json").read_text())
        busy = found["late_s"]["p95"] > stats.MAX_LATE_P95_S
        save(out, {"part": "baseline", "repeat": repeat, "probe": found, "machine_busy": busy})
        if not busy:
            return
    raise SystemExit("baseline: the PC was busy three times in a row; run it later")


def warm_up(queue: str, folder: Path) -> Rows:
    """Send throwaway jobs (negative numbers) one by one until both workers have finished one.

    One by one, because a Redis worker takes up to 100 waiting jobs at once, so a batch sent
    before both workers listen can all go to the first.
    """
    rows = Rows(folder)

    def finished() -> tuple[int, int]:
        ends = [r for r in rows.read() if r["e"] == "end"]
        return len(ends), len({r["worker"] for r in ends})

    async def send() -> int:
        q = QUEUES[queue]()
        await q.open()
        sent = 0
        end = time.time() + 30
        while (finished()[1] < WORKERS or sent < 80) and time.time() < end:
            sent += 1
            await q.send(-sent, str(uuid.uuid4()), time.time(), 0.05)
            await asyncio.sleep(0.02)
        await q.close()
        return sent

    sent = asyncio.run(send())
    if not rows.wait(lambda _: finished() == (sent, WORKERS), 10):
        raise RuntimeError(f"{queue}: warm-up jobs or workers missing: {finished()}, sent {sent}")
    return rows


def step(
    queue: str, rate: float, seconds: float, repeat: int, history: int, out: str
) -> dict[str, Any]:
    """One rate, taken again (at most three times in all) while the PC was busy with other work."""
    for _ in range(3):
        result = step_once(queue, rate, seconds, repeat, history, out)
        if not result["machine_busy"]:
            return result
    raise SystemExit(f"{queue} at {rate}: the PC was busy three times in a row; run it later")


def step_once(
    queue: str, rate: float, seconds: float, repeat: int, history: int, out: str
) -> dict[str, Any]:
    asyncio.run(reset(queue))
    if history:
        add_history(QUEUES[queue].url, history)
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        workers = start_workers(queue, folder, {})
        try:
            rows = warm_up(queue, folder)
            start = time.time() + 6  # both processes import the app first
            search = spawn("probe", str(seconds), str(start), f"{tmp}/probe.json")
            sender = spawn("produce", queue, str(rate), str(seconds), str(start), f"{tmp}/p.json")
            pids = {f"worker{i}": p.pid for i, p in enumerate(workers)}
            pids |= {"producer": sender.pid, "probe": search.pid}
            time.sleep(max(start - time.time(), 0))
            before = cpu_snapshot(pids)
            time.sleep(max(start + seconds - time.time(), 0))
            after = cpu_snapshot(pids)
            planned = round(rate * seconds)
            last = start + (planned - 1) / rate

            def all_started(found: list[dict[str, Any]]) -> bool:
                return len({r["job"] for r in found if r["job"] >= 0}) >= planned

            rows.wait(all_started, last + DRAIN_S - time.time(), every=1)
            assert sender.wait() == 0
            assert search.wait() == 0
            measured = [r for r in rows.read() if r["job"] >= 0]
        finally:
            kill(workers)
        produced = json.loads((folder / "p.json").read_text())
        found = json.loads((folder / "probe.json").read_text())
    result = {
        "part": "history" if history else "ramp",
        "queue": queue,
        "rate": rate,
        "repeat": repeat,
        "history": history,
        **stats.step_result(measured, planned, produced["sent"], last),
        "producer": produced,
        "probe": found,
        "cpu": cpu_share(before, after),
    }
    result["machine_busy"] = stats.machine_busy(result)
    if queue != "redis":
        result["tables"] = table_size(QUEUES[queue].url)
    save(out, result)
    return result


def measure(rates: list[float], seconds: float, repeat: int, history: int, out: str) -> None:
    baseline(seconds, repeat, out)
    order = ["postgres", "redis"] if repeat % 2 else ["redis", "postgres"]
    for queue in order:
        for rate in rates:
            if not step(queue, rate, seconds, repeat, 0, out)["keeps_up"]:
                break
    step("postgres", 100, seconds, repeat, history, out)


def measure_setting(
    rates: list[float], seconds: float, repeat: int, history: int, out: str
) -> None:
    """The follow-up: Postgres whose commits do not wait for the disk, with both others at 100."""
    baseline(seconds, repeat, out)

    def ramp() -> None:
        for rate in rates:
            if not step("postgres-nowait", rate, seconds, repeat, 0, out)["keeps_up"]:
                break

    parts = [
        lambda: step("redis", 100, seconds, repeat, 0, out),
        lambda: step("postgres", 100, seconds, repeat, 0, out),
        ramp,
    ]
    for part in parts if repeat % 2 else reversed(parts):
        part()
    step("postgres-nowait", 100, seconds, repeat, history, out)


def measure_own_db(rates: list[float], seconds: float, repeat: int, history: int, out: str) -> None:
    """The second follow-up: the queue in a Postgres server of its own, in two forms."""
    baseline(seconds, repeat, out)

    def ramp(queue: str) -> None:
        for rate in rates:
            if not step(queue, rate, seconds, repeat, 0, out)["keeps_up"]:
                break

    parts = [
        lambda: step("redis", 100, seconds, repeat, 0, out),
        lambda: step("postgres", 100, seconds, repeat, 0, out),
        lambda: ramp("postgres-own-db"),
        lambda: ramp("postgres-own-db-nowait"),
    ]
    for part in parts if repeat % 2 else reversed(parts):
        part()
    for queue in ("postgres-own-db", "postgres-own-db-nowait"):
        step(queue, 100, seconds, repeat, history, out)


# ---------------------------------------------------------------- failure cases


async def send_all(queue_name: str, jobs: list[tuple[int, str, float]]) -> None:
    queue = QUEUES[queue_name]()
    await queue.open()
    for job, book, seconds in jobs:
        await queue.send(job, book, time.time(), seconds)
    await queue.close()


ARRIVAL = 1_000_000  # numbers from here on are jobs that only keep the queue from being quiet


async def arrivals(queue_name: str) -> None:
    """One tiny new job per second, until killed."""
    queue = QUEUES[queue_name]()
    await queue.open()
    i = ARRIVAL
    while True:
        await queue.send(i, str(uuid.uuid4()), time.time(), 0.01)
        i += 1
        await asyncio.sleep(1)


def cases(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [r for r in rows if r["job"] < ARRIVAL]


def overlap(queue: str, book_lock: bool, out: str) -> None:
    """Two one-second jobs for each of 50 books, sent together."""
    asyncio.run(reset(queue))
    books = [str(uuid.uuid4()) for _ in range(50)]
    jobs = [(2 * i + k, b, 1.0) for i, b in enumerate(books) for k in (0, 1)]
    with tempfile.TemporaryDirectory() as tmp:
        workers = start_workers(queue, Path(tmp), {"book_lock": book_lock})
        try:
            rows = Rows(Path(tmp))
            asyncio.run(send_all(queue, jobs))
            finished = rows.wait(lambda r: sum(x["e"] == "end" for x in r) >= len(jobs), 60)
        finally:
            kill(workers)
    ran = rows.rows
    row = {"part": "overlap", "queue": queue, "book_lock": book_lock, "books": len(books)}
    row |= {"overlapping": stats.overlapping_books(ran), "all_finished": finished}
    took = max(r["t"] for r in ran) - min(r["t"] for r in ran)
    save(out, row | {"seconds": round(took, 1)})


def long_job(queue: str, book_lock: bool, arriving: bool, out: str) -> None:
    """Jobs longer than Redis's re-delivery time, on healthy workers."""
    seconds, idle_s = 15.0, 5.0
    asyncio.run(reset(queue))
    jobs = [(i, str(uuid.uuid4()), seconds) for i in range(5)]
    options = {"book_lock": book_lock, "idle_ms": int(idle_s * 1000)}
    with tempfile.TemporaryDirectory() as tmp:
        workers = start_workers(queue, Path(tmp), options)
        try:
            rows = Rows(Path(tmp))
            asyncio.run(send_all(queue, jobs))
            if arriving:
                workers.append(spawn("arrivals", queue))
            rows.wait(lambda r: False, 4 * seconds)  # long enough to see late repeats
        finally:
            kill(workers)
    ran = cases(rows.rows)
    runs = stats.runs_per_job(ran)
    row = {"part": "long_job", "queue": queue, "book_lock": book_lock, "job_s": seconds}
    row |= {"arriving": arriving}
    row |= {"idle_s": idle_s, "observed_s": 4 * seconds, "runs_per_job": sorted(runs.values())}
    save(out, row | {"overlapping": stats.overlapping_books(ran)})


async def recover_stalled() -> None:
    """What the app lacks: put jobs of a dead worker back, as the library's manual describes."""
    queue = QUEUES["postgres"]()
    await queue.open()
    while True:
        for job in await queue.app.job_manager.get_stalled_jobs():
            await queue.app.job_manager.retry_job(job)
        await asyncio.sleep(5)


def worker_kill(
    queue: str, recover: bool, arriving: bool, idle_s: float, horizon: float, out: str
) -> None:
    """Kill the only worker with jobs running and waiting, start another one at once."""
    asyncio.run(reset(queue))
    total = 200  # more than the 100 messages the Redis library takes at a time
    jobs = [(i, str(uuid.uuid4()), 3.0) for i in range(total)]
    options = {"idle_ms": int(idle_s * 1000)}
    procs: list[subprocess.Popen[bytes]] = []
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        try:
            asyncio.run(send_all(queue, jobs))
            first = start_workers(queue, folder, options, count=1)
            rows = Rows(folder)
            full = rows.wait(lambda r: sum(x["e"] == "start" for x in r) >= CONCURRENCY, 30, 0.1)
            time.sleep(1)
            kill(first)
            killed_at = time.time()
            assert full
            before = list(rows.read())
            procs = start_workers(queue, folder, options, count=1)
            if recover:
                procs.append(spawn("recover"))
            if arriving:
                procs.append(spawn("arrivals", queue))

            def all_ended(found: list[dict[str, Any]]) -> bool:
                return len({x["job"] for x in cases(found) if x["e"] == "end"}) == total

            rows.wait(all_ended, horizon, every=1)
        finally:
            kill(procs)
    row = {"part": "worker_kill", "queue": queue, "recover": recover, "idle_s": idle_s}
    row |= {"arriving": arriving}
    row |= {"horizon_s": horizon, "jobs": total}
    save(out, row | stats.after_kill(before, cases(rows.rows), killed_at, total))


async def burst(queue_name: str, seconds: float, path: str) -> None:
    """Send 200 jobs per second and note each confirmed one, until the server dies."""
    queue = QUEUES[queue_name]()
    await queue.open()
    confirmed: list[int] = []
    unknown: list[int] = []

    async def send(i: int) -> None:
        try:
            await asyncio.wait_for(queue.send(i, str(uuid.uuid4()), time.time(), 0.01), 3)
            confirmed.append(i)
        except Exception:
            unknown.append(i)

    print("sending", flush=True)
    start = time.time()
    tasks = []
    for i in range(round(200 * seconds)):
        await asyncio.sleep(max(start + i / 200 - time.time(), 0))
        tasks.append(asyncio.create_task(send(i)))
        if len(unknown) > 20:
            break
    await asyncio.gather(*tasks)
    state = {"confirmed": confirmed, "unknown": unknown}
    Path(path).write_text(json.dumps(state))  # noqa: ASYNC240
    print(f"confirmed {len(confirmed)}, no answer {len(unknown)}", flush=True)
    os._exit(0)  # the server is gone, so a clean close would only wait


def drain(queue: str, path: str, out: str) -> None:
    """After the restart: which confirmed jobs run?"""
    sent = json.loads(Path(path).read_text())
    confirmed = set(sent["confirmed"])
    with tempfile.TemporaryDirectory() as tmp:
        workers = start_workers(queue, Path(tmp), {})
        try:
            rows = Rows(Path(tmp))
            ran_all = rows.wait(lambda r: confirmed <= {x["job"] for x in r if x["e"] == "end"}, 60)
            time.sleep(3)
            ran = {r["job"] for r in rows.read() if r["e"] == "end"}
        finally:
            kill(workers)
    row = {"part": "server_kill", "queue": queue, "confirmed": len(confirmed)}
    row |= {"lost": len(confirmed - ran), "no_answer": len(sent["unknown"])}
    row |= {"no_answer_but_ran": len(ran - confirmed), "all_ran": ran_all}
    save(out, row)


MEASURE = {
    "measure": measure,
    "measure_setting": measure_setting,
    "measure_own_db": measure_own_db,
}


def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)

    def command(name: str, *names: str) -> argparse.ArgumentParser:
        p = sub.add_parser(name)
        for n in names:
            p.add_argument(n)
        return p

    command("setup")
    command("worker", "queue", "log", "options")
    command("produce", "queue", "rate", "seconds", "start", "out")
    command("probe", "seconds", "start", "out")
    command("measure", "rates", "seconds", "repeat", "history", "out")
    command("measure_setting", "rates", "seconds", "repeat", "history", "out")
    command("measure_own_db", "rates", "seconds", "repeat", "history", "out")
    command("overlap", "queue", "book_lock", "out")
    command("long_job", "queue", "book_lock", "arriving", "out")
    command("worker_kill", "queue", "recover", "arriving", "idle_s", "horizon", "out")
    command("recover")
    command("arrivals", "queue")
    command("reset", "queue")
    command("burst", "queue", "seconds", "path")
    command("drain", "queue", "path", "out")
    a = parser.parse_args()
    if a.cmd == "setup":
        setup()
    elif a.cmd == "worker":
        worker_main(a.queue, a.log, json.loads(a.options))
    elif a.cmd == "produce":
        asyncio.run(produce(a.queue, float(a.rate), float(a.seconds), float(a.start), a.out))
    elif a.cmd == "probe":
        asyncio.run(probe(float(a.seconds), float(a.start), a.out))
    elif a.cmd in MEASURE:
        rates = [float(r) for r in a.rates.split(",")]
        MEASURE[a.cmd](rates, float(a.seconds), int(a.repeat), int(a.history), a.out)
    elif a.cmd == "overlap":
        overlap(a.queue, a.book_lock == "1", a.out)
    elif a.cmd == "long_job":
        long_job(a.queue, a.book_lock == "1", a.arriving == "1", a.out)
    elif a.cmd == "worker_kill":
        worker_kill(
            a.queue, a.recover == "1", a.arriving == "1", float(a.idle_s), float(a.horizon), a.out
        )
    elif a.cmd == "recover":
        asyncio.run(recover_stalled())
    elif a.cmd == "arrivals":
        asyncio.run(arrivals(a.queue))
    elif a.cmd == "reset":
        asyncio.run(reset(a.queue))
    elif a.cmd == "burst":
        asyncio.run(burst(a.queue, float(a.seconds), a.path))
    elif a.cmd == "drain":
        drain(a.queue, a.path, a.out)


if __name__ == "__main__":
    main()
