"""The job of a killed worker finishes on another one (#503). Needs Docker (testcontainers).

The first test kills a real process. The others set up in the database what a kill leaves.
"""

import asyncio
import os
import signal
import subprocess
import sys
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from worker_to_kill import BATCH, quick

from book_rag.providers import FakeEmbedder
from book_rag_api.auth import DEV_OWNER
from book_rag_api.jobs import enqueue_ingestion
from book_rag_api.models import EMBEDDING_DIM, Book, Chunk, IngestionJob
from book_rag_worker.__main__ import init_schema, run
from book_rag_worker.config import WorkerSettings
from book_rag_worker.ingest import MAX_RETRIES, fail_stuck_jobs
from book_rag_worker.recovery import recover_jobs
from book_rag_worker.worker import HEARTBEAT_INTERVAL, Worker, build_worker

HOUR = timedelta(hours=1)


@pytest.fixture
async def worker(database_url: str, storage: Path) -> AsyncIterator[Worker]:
    settings = WorkerSettings(
        database_url=database_url, storage_dir=storage, embed_batch_size=BATCH
    )
    w = quick(build_worker(settings, embedder=FakeEmbedder(EMBEDDING_DIM)))
    await init_schema(w)
    async with w.engine.begin() as conn:  # the module's tests share one database
        await conn.execute(text("TRUNCATE procrastinate_jobs RESTART IDENTITY CASCADE"))
    async with w.app.open_async():
        yield w
    await w.engine.dispose()


async def add_job(w: Worker) -> uuid.UUID:
    async with AsyncSession(w.engine) as session:
        book = Book(title="Sách thử", storage_key="book.pdf", owner_id=DEV_OWNER)
        session.add(book)
        await session.flush()
        book_id = book.id
        await session.commit()
    return await enqueue_ingestion(w.engine, w.app, book_id)


async def add_dead_run(w: Worker, *, attempts: int = 0, status: str = "running") -> uuid.UUID:
    """A job started two hours ago by a worker that is gone, as a kill leaves it."""
    job_id = await add_job(w)
    old = datetime.now(UTC) - 2 * HOUR
    async with w.engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE procrastinate_jobs SET status = 'doing', worker_id = NULL, attempts = :n"
                " WHERE args->>'job_id' = :id"
            ),
            {"n": attempts, "id": str(job_id)},
        )
        await conn.execute(
            text(
                "UPDATE ingestion_jobs SET status = :s, created_at = :old, started_at = :old"
                " WHERE id = :id"
            ),
            {"s": status, "old": old, "id": job_id},
        )
    return job_id


async def state(w: Worker, job_id: uuid.UUID) -> tuple[str, str, int]:
    """(status the app shows, status in the queue, finished or returned runs)."""
    async with AsyncSession(w.engine) as session:
        job = await session.get(IngestionJob, job_id)
        assert job is not None
        row = (
            await session.execute(
                text(
                    "SELECT status::text, attempts FROM procrastinate_jobs"
                    " WHERE args->>'job_id' = :id"
                ),
                {"id": str(job_id)},
            )
        ).one()
        return job.status, row[0], row[1]


def start_worker_process(database_url: str, storage: Path) -> subprocess.Popen[str]:
    script = Path(__file__).with_name("worker_to_kill.py")
    return subprocess.Popen(
        [sys.executable, str(script), database_url, str(storage)], stdout=subprocess.PIPE, text=True
    )


async def recover(w: Worker) -> None:
    """Two checks in a row: the first only notes the job."""
    await recover_jobs(w, await recover_jobs(w, set()))


async def test_the_job_of_a_killed_worker_finishes_on_another(
    worker: Worker, database_url: str, storage: Path
) -> None:
    job_id = await add_job(worker)
    first = start_worker_process(database_url, storage)
    stop = asyncio.Event()
    second: asyncio.Task[None] | None = None
    try:
        assert first.stdout is not None
        line = await asyncio.wait_for(asyncio.to_thread(first.stdout.readline), 60)
        pid = int(line)  # from the process itself: on Windows `first` may be a launcher

        # The other worker runs beside it. The job makes no progress for longer than the limit,
        # but its worker is alive, so nobody takes the job away.
        second = asyncio.create_task(run(worker, stop))
        await asyncio.sleep(worker.dead_after + 3 * worker.recovery_interval)
        assert await state(worker, job_id) == ("running", "doing", 0)

        os.kill(pid, getattr(signal, "SIGKILL", signal.SIGTERM))  # SIGTERM kills on Windows
        async with asyncio.timeout(60):
            while (await state(worker, job_id))[1] != "succeeded":
                assert not second.done()
                await asyncio.sleep(0.2)
        assert await state(worker, job_id) == ("succeeded", "succeeded", 2)
        async with AsyncSession(worker.engine) as session:
            job = await session.get(IngestionJob, job_id)
            assert job is not None
            of_book = select(func.count()).where(Chunk.book_id == job.book_id)
            total = (await session.execute(of_book)).scalar_one()
            missing = (await session.execute(of_book.where(Chunk.embedding.is_(None)))).scalar_one()
            distinct = select(func.count(Chunk.ordinal.distinct())).where(
                Chunk.book_id == job.book_id
            )
            assert total > BATCH and missing == 0
            assert (await session.execute(distinct)).scalar_one() == total
    finally:
        first.kill()
        first.wait()
        stop.set()
        if second is not None:
            await asyncio.wait_for(second, 60)


async def test_a_job_is_recovered_only_when_it_looks_dead_twice(worker: Worker) -> None:
    job_id = await add_dead_run(worker)
    seen = await recover_jobs(worker, set())
    assert await state(worker, job_id) == ("running", "doing", 0)
    assert await recover_jobs(worker, seen) == seen
    assert await state(worker, job_id) == ("queued", "todo", 1)
    assert await recover_jobs(worker, seen) == set()  # back in the queue: not dead any more


async def test_the_hourly_sweep_leaves_a_recovered_job_alone(worker: Worker) -> None:
    job_id = await add_dead_run(worker)
    await recover(worker)
    await fail_stuck_jobs(worker.engine, HOUR)
    assert await state(worker, job_id) == ("queued", "todo", 1)


async def test_a_job_the_sweep_failed_first_is_still_recovered(worker: Worker) -> None:
    job_id = await add_dead_run(worker)
    await fail_stuck_jobs(worker.engine, HOUR)
    assert (await state(worker, job_id))[0] == "failed"
    await recover(worker)
    assert await state(worker, job_id) == ("queued", "todo", 1)


async def test_a_job_that_keeps_killing_its_worker_fails(worker: Worker) -> None:
    job_id = await add_dead_run(worker, attempts=MAX_RETRIES)
    await recover(worker)
    assert (await state(worker, job_id))[:2] == ("failed", "failed")


async def test_a_job_killed_after_its_last_write_does_not_run_again(worker: Worker) -> None:
    job_id = await add_dead_run(worker, status="succeeded")
    await recover(worker)
    assert (await state(worker, job_id))[:2] == ("succeeded", "succeeded")


def test_a_worker_that_is_stopping_does_not_count_as_dead() -> None:
    """It sends no sign of life while its last jobs use up the shutdown time."""
    w = build_worker(WorkerSettings(shutdown_timeout=100), embedder=FakeEmbedder(EMBEDDING_DIM))
    assert w.dead_after > 100 + HEARTBEAT_INTERVAL
    assert w.recovery_interval > w.heartbeat_interval
