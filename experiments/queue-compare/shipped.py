"""The upload queue as the app ships it: the rate it holds, and the repair loop with a long queue.

Runs in the containers of compose.shipped.yaml; plan and limits: PREREG-502.md. Prints one JSON line
per result on standard output.

  python shipped.py worker                      # the app's worker, with a job that only waits
  python shipped.py ramp 3 30 10,50,100         # repeats, seconds per rate, jobs per second
  python shipped.py repair 1000,10000           # waiting books; stop the workers first
"""

import asyncio
import json
import logging
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

import stats
from redis import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from book_rag_api.db import create_engine
from book_rag_api.jobs import (
    JOB_ID_HEADER,
    QUEUE_NAME,
    create_queue,
    enqueue_ingestion,
    send_ingestion,
)
from book_rag_worker import ingest, repair
from book_rag_worker import worker as worker_module
from book_rag_worker.config import WorkerSettings
from book_rag_worker.worker import Timing, build_worker

DATABASE_URL = os.environ["DATABASE_URL"]
REDIS_URL = os.environ["REDIS_URL"]
JOB_S = 0.01
SENDERS = 2
DRAIN_S = 6.0  # over the 5 s limit
CPU_KEY = "bench:cpu"


def show(row: dict[str, Any]) -> None:
    print(json.dumps(row), flush=True)


def own_cpu() -> float:
    """Processor seconds this container has used."""
    return int(Path("/sys/fs/cgroup/cpu.stat").read_text().split("usage_usec ")[1].split()[0]) / 1e6


# ---------------------------------------------------------------- worker


async def small_job(engine: AsyncEngine, job_id: uuid.UUID, *_: object) -> None:
    """In place of `run_ingestion`: the same first and last write to the job row, no book."""
    run = await ingest._start(engine, job_id)
    if run is None:
        return
    await asyncio.sleep(JOB_S)
    await ingest._update_job(engine, run, status="succeeded", stage=None, finished_at=ingest._now())


def report_cpu() -> None:
    redis = Redis.from_url(REDIS_URL)
    while True:
        redis.hset(CPU_KEY, os.uname().nodename, own_cpu())
        time.sleep(1)


def run_worker() -> int:
    subprocess.Popen([sys.executable, __file__, "report-cpu"])
    worker_module.run_ingestion = small_job  # type: ignore[assignment]
    return build_worker(WorkerSettings(embedding_provider="fake", vector_store="postgres")).start()


# ---------------------------------------------------------------- rate


async def add_books(engine: AsyncEngine, count: int) -> list[uuid.UUID]:
    async with engine.begin() as conn:
        await conn.execute(text("TRUNCATE books CASCADE"))
        rows = await conn.scalars(
            text(
                "INSERT INTO books (id, owner_id, title, storage_key)"
                " SELECT gen_random_uuid(), 'bench', 'b', 'k' FROM generate_series(1, :n)"
                " RETURNING id"
            ),
            {"n": count},
        )
        return list(rows)


async def send_at_fixed_times(which: int, rate: float, start: float) -> None:
    """One of the sending processes: every SENDERS-th book, whatever the queue does."""
    engine, queue = create_engine(DATABASE_URL), create_queue(REDIS_URL)
    async with engine.connect() as conn:
        books = list(await conn.scalars(text("SELECT id FROM books ORDER BY id")))
    sent: dict[str, float] = {}
    late: list[float] = []

    async def send(book: uuid.UUID, due: float) -> None:
        late.append(time.time() - due)
        sent[str(await enqueue_ingestion(engine, queue, book))] = due

    tasks = []
    for i in range(which, len(books), SENDERS):
        due = start + i / rate
        await asyncio.sleep(max(due - time.time(), 0))
        tasks.append(asyncio.create_task(send(books[i], due)))
    left = start + len(books) / rate + DRAIN_S - time.time()
    _, pending = await asyncio.wait(tasks, timeout=max(left, 0.1))
    for task in pending:
        task.cancel()
    results = await asyncio.gather(*tasks, return_exceptions=True)
    errors = [repr(r)[:200] for r in results if isinstance(r, Exception)]
    show({"sent": sent, "late": late, "errors": len(errors), "error": errors[:1]})


async def cpu(engine: AsyncEngine, redis: Redis) -> dict[str, float]:
    async with engine.connect() as conn:
        db = await conn.scalar(text("SELECT pg_read_file('/sys/fs/cgroup/cpu.stat')"))
    info: Any = redis.info("cpu")
    workers: Any = redis.hgetall(CPU_KEY)
    return {
        "t": time.time(),
        "db": int(str(db).split("usage_usec ")[1].split()[0]) / 1e6,
        "redis": info["used_cpu_sys"] + info["used_cpu_user"],
        "senders": own_cpu(),
        **{f"worker {k.decode()}": float(v) for k, v in workers.items()},
    }


async def settle(engine: AsyncEngine, redis: Redis) -> None:
    """After a missed rate thousands of jobs wait and some run. Drop the first and let the others
    end, or emptying the tables and a job's write block each other."""
    redis.delete(QUEUE_NAME)
    async with engine.begin() as conn:
        await conn.execute(
            text("UPDATE ingestion_jobs SET status = 'failed' WHERE status = 'queued'")
        )
    for _ in range(60):
        async with engine.connect() as conn:
            running = text("SELECT count(*) FROM ingestion_jobs WHERE status = 'running'")
            if not await conn.scalar(running):
                return
        await asyncio.sleep(0.5)
    raise SystemExit("jobs of the step before are still running")


async def step(rate: float, seconds: float, repeat: int) -> dict[str, Any]:
    engine, redis = create_engine(DATABASE_URL), Redis.from_url(REDIS_URL)
    await settle(engine, redis)
    redis.delete(CPU_KEY)
    planned = round(rate * seconds)
    await add_books(engine, planned)
    async with engine.connect() as conn:  # nothing before a step counts, the vacuum included
        await (await conn.execution_options(isolation_level="AUTOCOMMIT")).execute(
            text("VACUUM ANALYZE books, ingestion_jobs")
        )
    start = time.time() + 5  # the senders import the app first
    senders = [
        subprocess.Popen(  # noqa: ASYNC220 (starts at once)
            [sys.executable, __file__, "send", str(i), str(rate), str(start)],
            stdout=subprocess.PIPE,
        )
        for i in range(SENDERS)
    ]
    await asyncio.sleep(start - time.time())
    before = await cpu(engine, redis)
    await asyncio.sleep(start + seconds - time.time())
    after = await cpu(engine, redis)
    found = [json.loads((await asyncio.to_thread(p.communicate))[0]) for p in senders]
    due = {job: t for f in found for job, t in f["sent"].items()}
    last = start + (planned - 1) / rate
    count = text("SELECT count(*) FROM ingestion_jobs WHERE started_at IS NOT NULL")
    while time.time() < last + DRAIN_S:
        async with engine.connect() as conn:
            if await conn.scalar(count) == planned:
                break
        await asyncio.sleep(0.5)
    async with engine.connect() as conn:
        started = (
            await conn.execute(
                text(
                    "SELECT id::text, extract(epoch FROM started_at), attempts"
                    " FROM ingestion_jobs WHERE started_at IS NOT NULL"
                )
            )
        ).all()
    rows = [
        {"e": "start", "job": job, "t": float(t), "planned": due[job]}
        for job, t, _ in started
        if job in due
    ]
    late = stats.summary([x for f in found for x in f["late"]])
    result = stats.step_result(rows, planned, len(due), last)
    wall = after["t"] - before["t"]
    row = {
        "part": "ramp",
        "queue": "shipped",
        "rate": rate,
        "repeat": repeat,
        **result,
        "send_late_s": late,
        "send_errors": [f["error"] for f in found if f["errors"]],
        "more_than_one_run": sum(a > 1 for _, _, a in started),
        "cpu": {k: round((after[k] - before.get(k, 0)) / wall, 2) for k in after if k != "t"},
        # The sender was late, so a miss says nothing about the queue.
        "driver_late": not result["keeps_up"] and late["p95"] > stats.MAX_LATE_P95_S,
    }
    await engine.dispose()
    return row


async def ramp(repeats: int, seconds: float, rates: list[float]) -> None:
    await step(20, 5, 0)  # warm-up: every process has its connections; not shown
    for repeat in range(1, repeats + 1):
        for rate in rates:
            for _ in range(3):
                row = await step(rate, seconds, repeat)
                show(row)
                if not row["driver_late"]:
                    break
            if not row["keeps_up"]:
                break


# ---------------------------------------------------------------- repair


async def add_waiting(engine: AsyncEngine, count: int) -> list[str]:
    await add_books(engine, count)
    async with engine.begin() as conn:
        rows = await conn.scalars(
            text(
                "INSERT INTO ingestion_jobs (id, book_id)"
                " SELECT gen_random_uuid(), id FROM books RETURNING id::text"
            )
        )
        return list(rows)


def add_messages(redis: Redis, jobs: list[str]) -> None:
    """Copies of one real message, because sending 100,000 takes minutes."""
    send_ingestion(create_queue(REDIS_URL), uuid.uuid4())
    [raw] = redis.lrange(QUEUE_NAME, 0, -1)  # type: ignore[misc]
    redis.delete(QUEUE_NAME)
    message = json.loads(raw)
    with redis.pipeline(transaction=False) as pipe:
        for i, job in enumerate(jobs):
            message["headers"][JOB_ID_HEADER] = job
            pipe.lpush(QUEUE_NAME, json.dumps(message))
            if i % 1000 == 999:
                pipe.execute()
        pipe.execute()


def time_repair(sizes: list[int]) -> None:
    redis = Redis.from_url(REDIS_URL)
    settings = WorkerSettings(embedding_provider="fake", vector_store="postgres")
    worker = build_worker(settings, timing=Timing(repair_limit=600))

    def one_pass() -> tuple[float, list[uuid.UUID]]:
        redis.delete(repair.TURN_KEY)
        begin = time.perf_counter()
        found = asyncio.run(worker._repair())
        return round(time.perf_counter() - begin, 2), found

    for size in sizes:
        redis.delete(QUEUE_NAME, repair.SUSPECTS_KEY)

        async def fill(count: int = size) -> list[str]:
            engine = create_engine(DATABASE_URL)
            jobs = await add_waiting(engine, count)
            await engine.dispose()
            return jobs

        add_messages(redis, asyncio.run(fill()))
        passes = [one_pass() for _ in range(3)]
        assert not any(found for _, found in passes)
        redis.delete(QUEUE_NAME)  # Redis has lost every message
        lost = [one_pass() for _ in range(2)]
        begin = time.perf_counter()
        for job in lost[1][1]:
            send_ingestion(worker.app, job)
        show(
            {
                "part": "repair",
                "waiting": size,
                "pass_s": [s for s, _ in passes],
                "pass_all_lost_s": [s for s, _ in lost],
                "sent_again": len(lost[1][1]),
                "sending_again_s": round(time.perf_counter() - begin, 2),
                "messages": redis.llen(QUEUE_NAME),
            }
        )


def main() -> int:
    logging.basicConfig(level=logging.WARNING)  # to standard error
    command, *args = sys.argv[1:]
    if command == "worker":
        return run_worker()
    if command == "report-cpu":
        report_cpu()
    elif command == "send":
        asyncio.run(send_at_fixed_times(int(args[0]), float(args[1]), float(args[2])))
    elif command == "ramp":
        rates = [float(r) for r in args[2].split(",")]
        asyncio.run(ramp(int(args[0]), float(args[1]), rates))
    elif command == "repair":
        time_repair([int(n) for n in args[0].split(",")])
    else:
        raise SystemExit(__doc__)
    return 0


if __name__ == "__main__":
    sys.exit(main())
