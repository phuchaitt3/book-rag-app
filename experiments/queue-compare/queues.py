"""The two queues behind one small interface: send a job, run a worker (#419).

A job is (index, book, planned send time, seconds of work). A worker appends one JSON line per
start and end of a job to its own log file, so counting needs neither queue's own tables.
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
import time
import uuid
from typing import Any

import procrastinate
from redis.asyncio import Redis
from taskiq.receiver import Receiver
from taskiq_redis import RedisStreamBroker

DATABASE_URL = os.environ["DATABASE_URL"]
QUEUE_DATABASE_URL = os.environ["QUEUE_DATABASE_URL"]  # the server of its own
REDIS_URL = os.environ["REDIS_URL"]
CONCURRENCY = 20  # jobs at once per worker process


class Log:
    """Start and end lines of one worker process; times are wall clock, one machine."""

    def __init__(self, path: str) -> None:
        self.file = open(path, "a", buffering=1)  # noqa: SIM115  (lives as long as the process)

    def write(self, event: str, job: int, book: str, planned: float) -> None:
        row = {"e": event, "job": job, "book": book, "planned": planned, "t": time.time()}
        self.file.write(json.dumps(row) + "\n")


async def work(log: Log, job: int, book: str, planned: float, seconds: float) -> None:
    log.write("start", job, book, planned)
    await asyncio.sleep(seconds)
    log.write("end", job, book, planned)


def postgres_app(url: str, options: str = "") -> procrastinate.App:
    return procrastinate.App(
        connector=procrastinate.PsycopgConnector(
            conninfo=url, min_size=2, max_size=20, kwargs={"options": options}
        )
    )


class PostgresQueue:
    name = "postgres"
    url = DATABASE_URL
    options = ""  # settings of the queue's own connections

    async def open(self) -> None:
        self.app = postgres_app(self.url, self.options)
        await self.app.open_async()

    async def send(self, job: int, book: str, planned: float, seconds: float) -> None:
        # As `enqueue_ingestion` does it: one lock per book.
        await self.app.configure_task("job", lock=book).defer_async(
            job=job, book=book, planned=planned, seconds=seconds
        )

    async def close(self) -> None:
        await self.app.close_async()

    async def reset(self) -> None:
        await self.app.connector.execute_query_async(
            "TRUNCATE procrastinate_jobs, procrastinate_events, procrastinate_workers CASCADE"
        )

    @classmethod
    async def run_worker(cls, log: Log, options: dict[str, Any]) -> None:
        app = postgres_app(cls.url, cls.options)

        @app.task(name="job")
        async def run(job: int, book: str, planned: float, seconds: float) -> None:
            await work(log, job, book, planned, seconds)

        async with app.open_async():
            await app.run_worker_async(concurrency=CONCURRENCY)


class PostgresNoWaitQueue(PostgresQueue):
    """A commit does not wait for the disk; see the follow-up in PREREG-419.md."""

    name = "postgres-nowait"
    options = "-c synchronous_commit=off"


class PostgresOwnDbQueue(PostgresQueue):
    """The queue in a Postgres server of its own; see the second follow-up in PREREG-419.md."""

    name = "postgres-own-db"
    url = QUEUE_DATABASE_URL


class PostgresOwnDbNoWaitQueue(PostgresOwnDbQueue):
    """A server of its own, and a commit does not wait for the disk."""

    name = "postgres-own-db-nowait"
    options = "-c synchronous_commit=off"


class RedisQueue:
    name = "redis"

    def _broker(self, options: dict[str, Any] | None = None) -> RedisStreamBroker:
        opts = options or {}
        # "0": a new consumer group also reads jobs sent before the first worker started.
        broker = RedisStreamBroker(
            REDIS_URL,
            consumer_id="0",
            idle_timeout=int(opts.get("idle_ms", 600_000)),
            unacknowledged_lock_timeout=30,
        )
        return broker

    async def open(self) -> None:
        self.broker = self._broker()
        self.task = self.broker.register_task(_never_called, task_name="job")
        await self.broker.startup()

    async def send(self, job: int, book: str, planned: float, seconds: float) -> None:
        await self.task.kiq(job=job, book=book, planned=planned, seconds=seconds)

    async def close(self) -> None:
        await self.broker.shutdown()

    async def reset(self) -> None:
        async with Redis.from_url(REDIS_URL) as redis:
            await redis.flushdb()
        await self.broker._declare_consumer_group()

    @staticmethod
    async def run_worker(log: Log, options: dict[str, Any]) -> None:
        broker = RedisQueue()._broker(options)
        broker.is_worker_process = True
        redis = Redis.from_url(REDIS_URL)

        async def run(job: int, book: str, planned: float, seconds: float) -> None:
            if not options.get("book_lock"):
                await work(log, job, book, planned, seconds)
                return
            # What the library lacks: wait for the book's lock, which expires if a worker dies.
            async with redis.lock(f"book:{book}", timeout=60, sleep=0.05):
                await work(log, job, book, planned, seconds)

        broker.register_task(run, task_name="job")
        await broker.startup()
        receiver = Receiver(broker, max_async_tasks=CONCURRENCY, run_startup=False)
        await receiver.listen(asyncio.Event())


async def _never_called(job: int, book: str, planned: float, seconds: float) -> None:
    """The producer only needs the task's name and arguments."""


QUEUES = {
    "postgres": PostgresQueue,
    "postgres-nowait": PostgresNoWaitQueue,
    "postgres-own-db": PostgresOwnDbQueue,
    "postgres-own-db-nowait": PostgresOwnDbNoWaitQueue,
    "redis": RedisQueue,
}


def worker_main(queue: str, log_path: str, options: dict[str, Any]) -> None:
    """Entry point of a worker process; it runs until it is killed."""
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    asyncio.run(QUEUES[queue].run_worker(Log(log_path), options))


def new_book() -> str:
    return str(uuid.uuid4())
