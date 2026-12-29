"""Failure modes of ingestion (ADR 0019, issues 229 and 502) that need no second process: each run
is one call. Killed and stopped workers are in test_worker_process.py. Each test is a row of
docs/operations/failure-modes.md.
"""

import asyncio
import math
import socket
from collections.abc import Sequence
from datetime import UTC, datetime
from email.message import Message
from pathlib import Path
from urllib.error import HTTPError

import asyncpg
import pytest
from httpx import ASGITransport, AsyncClient
from jobs_in_db import add_book, add_job, chunk_state, job_of
from redis.asyncio import Redis
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncEngine

from book_rag.providers import FakeEmbedder
from book_rag_api.auth import DEV_OWNER, DEV_USER_HEADER
from book_rag_api.config import Settings
from book_rag_api.main import create_app
from book_rag_api.models import EMBEDDING_DIM, IngestionJob
from book_rag_worker.config import WorkerSettings
from book_rag_worker.ingest import MAX_ATTEMPTS, is_transient, run_ingestion
from book_rag_worker.lease import lease_key
from book_rag_worker.worker import Timing, Worker, build_worker

BATCH = 2  # the test book has only 6 chunks, so small batches give it several


class CountingEmbedder(FakeEmbedder):
    """The fake embedder (with its injected errors) that also counts `embed` calls."""

    def __init__(
        self,
        *,
        batch_delay: float = 0.0,
        error_rate: float = 0.0,
        errors: Sequence[Exception | None] | None = None,
        error: Exception | None = None,
    ) -> None:
        super().__init__(
            EMBEDDING_DIM,
            batch_delay=batch_delay,
            error_rate=error_rate,
            errors=errors,
            error=error,
        )
        self.calls = 0

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        self.calls += 1
        return await super().embed(texts)


class HoldingEmbedder(CountingEmbedder):
    """Embeds `good_batches` batches, then waits until `go` is set."""

    def __init__(self, good_batches: int = 0) -> None:
        super().__init__()
        self.good_batches = good_batches
        self.held = asyncio.Event()
        self.go = asyncio.Event()

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        if self.calls >= self.good_batches:
            self.held.set()
            await asyncio.wait_for(self.go.wait(), 30)  # a broken lease must fail, not hang
        return await super().embed(texts)


pytestmark = pytest.mark.usefixtures("app_qdrant")


def make_worker(storage: Path, embedder: FakeEmbedder, timing: Timing | None = None) -> Worker:
    settings = WorkerSettings(storage_dir=storage, embed_batch_size=BATCH)
    return build_worker(settings, embedder=embedder, timing=timing)


async def expected_chunks(engine: AsyncEngine, redis: Redis, storage: Path) -> int:
    """How many chunks the test book has: a clean run on a throwaway book."""
    book_id = await add_book(engine)
    job_id = await add_job(engine, book_id)
    await make_worker(storage, CountingEmbedder()).run_job(engine, redis, job_id)
    ordinals, missing = await chunk_state(engine, book_id)
    assert missing == 0
    return len(ordinals)


@pytest.mark.parametrize(
    ("error", "transient"),
    [
        (ConnectionRefusedError(111, "refused"), True),
        (OSError("Multiple exceptions: [Errno 111] ..., [Errno 111] ..."), True),
        (socket.gaierror(-2, "Name or service not known"), True),
        (asyncpg.CannotConnectNowError("the database system is starting up"), True),
        (asyncpg.AdminShutdownError("terminating connection"), True),
        (asyncpg.UndefinedTableError("no such table"), False),
        (FileNotFoundError(2, "No such file"), False),
        (ValueError("bad"), False),
    ],
)
def test_which_errors_another_try_may_mend(error: Exception, transient: bool) -> None:
    assert is_transient(error) is transient


# --- a run that ends halfway ------------------------------------------------------------------


async def test_a_run_cut_off_halfway_leaves_partial_chunks_and_the_next_completes_them(
    engine: AsyncEngine, redis: Redis, storage: Path
) -> None:
    total = await expected_chunks(engine, redis, storage)
    assert total > 2 * BATCH  # the book must span several batches for a "mid" to exist
    book_id = await add_book(engine)
    job_id = await add_job(engine, book_id)

    # Cancelling `run_ingestion` writes nothing, so the row looks as after a kill.
    dying = HoldingEmbedder(good_batches=2)
    task = asyncio.create_task(
        run_ingestion(engine, job_id, lambda key: (storage / key).read_bytes(), dying, BATCH)
    )
    await asyncio.wait_for(dying.held.wait(), 60)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    job = await job_of(engine, job_id)
    assert (job.status, job.stage) == ("running", "embed")
    assert await chunk_state(engine, book_id) == (list(range(total)), total - 2 * BATCH)

    async with engine.begin() as conn:  # what the repair loop does
        await conn.execute(
            update(IngestionJob).where(IngestionJob.id == job_id).values(status="queued")
        )
    await make_worker(storage, CountingEmbedder()).run_job(engine, redis, job_id)

    job = await job_of(engine, job_id)
    assert (job.status, job.error, job.attempts) == ("succeeded", None, 2)
    assert await chunk_state(engine, book_id) == (list(range(total)), 0)


async def test_a_stopped_run_gives_its_job_and_its_book_back(
    engine: AsyncEngine, redis: Redis, storage: Path
) -> None:
    embedder = HoldingEmbedder()
    book_id = await add_book(engine)
    job_id = await add_job(engine, book_id)
    task = asyncio.create_task(make_worker(storage, embedder).run_job(engine, redis, job_id))
    await asyncio.wait_for(embedder.held.wait(), 60)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    job = await job_of(engine, job_id)
    assert (job.status, job.stage, job.attempts) == ("queued", None, 0)  # the run does not count
    assert job.error and "shutdown" in job.error
    assert await redis.get(lease_key(book_id)) is None


# --- one run per book -------------------------------------------------------------------------


async def test_two_messages_for_one_job_run_it_once(
    engine: AsyncEngine, redis: Redis, storage: Path
) -> None:
    total = await expected_chunks(engine, redis, storage)
    embedder = CountingEmbedder(batch_delay=0.05)  # shared, so the calls of both are counted
    first, second = (make_worker(storage, embedder) for _ in range(2))
    book_id = await add_book(engine)
    job_id = await add_job(engine, book_id)

    await asyncio.gather(*(w.run_job(engine, redis, job_id) for w in (first, second)))

    assert embedder.calls == math.ceil(total / BATCH)  # one run's worth of embedding, not two
    job = await job_of(engine, job_id)
    assert (job.status, job.error, job.attempts) == ("succeeded", None, 1)
    assert await chunk_state(engine, book_id) == (list(range(total)), 0)


async def test_two_jobs_for_one_book_never_overlap_and_both_finish(
    engine: AsyncEngine, redis: Redis, storage: Path
) -> None:
    embedder = HoldingEmbedder()
    worker = make_worker(storage, embedder)
    book_id = await add_book(engine)
    first, second = await add_job(engine, book_id), await add_job(engine, book_id)

    running = asyncio.create_task(worker.run_job(engine, redis, first))
    await asyncio.wait_for(embedder.held.wait(), 60)
    assert await worker.run_job(engine, redis, second) is None
    assert (await job_of(engine, second)).status == "queued"  # untouched: it can run later
    embedder.go.set()
    await running
    await worker.run_job(engine, redis, second)

    assert [(await job_of(engine, j)).status for j in (first, second)] == ["succeeded"] * 2
    ordinals, missing = await chunk_state(engine, book_id)
    assert ordinals == list(range(len(ordinals))) and missing == 0


async def test_a_run_keeps_its_book_for_longer_than_the_lease(
    engine: AsyncEngine, redis: Redis, storage: Path
) -> None:
    embedder = HoldingEmbedder()
    worker = make_worker(storage, embedder, Timing(lease=1.0, renew=0.2))
    book_id = await add_book(engine)
    first, second = await add_job(engine, book_id), await add_job(engine, book_id)
    running = asyncio.create_task(worker.run_job(engine, redis, first))
    await asyncio.wait_for(embedder.held.wait(), 60)
    await asyncio.sleep(2.5)
    await worker.run_job(engine, redis, second)
    assert (await job_of(engine, second)).status == "queued"
    embedder.go.set()
    await running
    assert (await job_of(engine, first)).status == "succeeded"


async def test_a_run_goes_on_when_redis_forgets_its_lease(
    engine: AsyncEngine, redis: Redis, storage: Path
) -> None:
    embedder = HoldingEmbedder()
    worker = make_worker(storage, embedder, Timing(lease=30.0, renew=0.2))
    book_id = await add_book(engine)
    job_id = await add_job(engine, book_id)
    running = asyncio.create_task(worker.run_job(engine, redis, job_id))
    await asyncio.wait_for(embedder.held.wait(), 60)
    await redis.flushall()
    async with asyncio.timeout(10):
        # It takes the lease again.
        while not await redis.exists(lease_key(book_id)):  # noqa: ASYNC110
            await asyncio.sleep(0.05)
    embedder.go.set()
    await running
    assert (await job_of(engine, job_id)).status == "succeeded"


async def test_a_run_stops_when_another_has_taken_its_book(
    engine: AsyncEngine, redis: Redis, storage: Path
) -> None:
    embedder = HoldingEmbedder()
    worker = make_worker(storage, embedder, Timing(lease=30.0, renew=0.2))
    book_id = await add_book(engine)
    job_id = await add_job(engine, book_id)
    running = asyncio.create_task(worker.run_job(engine, redis, job_id))
    await asyncio.wait_for(embedder.held.wait(), 60)
    await redis.set(lease_key(book_id), "another run")
    assert await asyncio.wait_for(running, 10) is None  # though the embedder never answered
    assert (await job_of(engine, job_id)).status == "running"  # it wrote nothing more
    assert await redis.get(lease_key(book_id)) == b"another run"


async def test_a_run_that_was_given_up_cannot_write_to_the_newer_run(
    engine: AsyncEngine, redis: Redis, storage: Path
) -> None:
    """A machine that slept wakes up in the middle of a book that has been started again."""
    embedder = HoldingEmbedder(good_batches=1)
    job_id = await add_job(engine)
    running = asyncio.create_task(make_worker(storage, embedder).run_job(engine, redis, job_id))
    await asyncio.wait_for(embedder.held.wait(), 60)
    newer = datetime.now(UTC)
    async with engine.begin() as conn:
        await conn.execute(
            update(IngestionJob)
            .where(IngestionJob.id == job_id)
            .values(started_at=newer, stage="parse")
        )
    embedder.go.set()
    assert await running is None
    job = await job_of(engine, job_id)
    assert (job.status, job.stage, job.started_at) == ("running", "parse", newer)


# --- embedder failures ------------------------------------------------------------------------


async def test_transient_embedder_failures_back_off_then_succeed(
    engine: AsyncEngine, redis: Redis, storage: Path
) -> None:
    total = await expected_chunks(engine, redis, storage)
    # One scripted error per embed call: the first two runs fail, the third works.
    embedder = CountingEmbedder(errors=[ConnectionError("model server down"), TimeoutError()])
    worker = make_worker(storage, embedder)
    book_id = await add_book(engine)
    job_id = await add_job(engine, book_id)

    waits = [await worker.run_job(engine, redis, job_id) for _ in range(MAX_ATTEMPTS)]

    assert waits == [3.0, 9.0, None]  # seconds before the next run
    job = await job_of(engine, job_id)
    assert (job.status, job.error, job.attempts) == ("succeeded", None, MAX_ATTEMPTS)
    assert await chunk_state(engine, book_id) == (list(range(total)), 0)


@pytest.mark.parametrize(
    "error",
    [
        ValueError("model rejected the input"),
        HTTPError("http://ollama/api/embed", 400, "Bad Request", Message(), None),
    ],
    ids=["value-error", "http-400"],
)
async def test_a_permanent_embedder_error_fails_once_and_the_api_shows_why(
    engine: AsyncEngine, redis: Redis, database_url: str, storage: Path, error: Exception
) -> None:
    embedder = CountingEmbedder(error_rate=1.0, error=error)
    worker = make_worker(storage, embedder)
    job_id = await add_job(engine)

    for _ in range(MAX_ATTEMPTS + 1):  # more messages than there are starts
        assert await worker.run_job(engine, redis, job_id) is None

    assert embedder.calls == 1  # not retried
    app = create_app(Settings(environment="test", database_url=database_url))
    async with (
        app.router.lifespan_context(app),
        AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
            headers={DEV_USER_HEADER: DEV_OWNER},
        ) as client,
    ):
        body = (await client.get(f"/ingestion-jobs/{job_id}")).json()
    assert body["status"] == "failed"
    assert type(error).__name__ in body["error"]
    assert body["finished_at"] is not None
