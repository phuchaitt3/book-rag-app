"""One pass of the repair loop (#502, #503): what it sends, returns, fails and leaves alone."""

import time
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from jobs_in_db import add_book, add_job, job_of
from redis.asyncio import Redis
from sqlalchemy import delete, update
from sqlalchemy.ext.asyncio import AsyncEngine
from testcontainers.community.redis import RedisContainer
from throwaway_db import redis_url

from book_rag_api.jobs import create_queue, send_ingestion
from book_rag_api.models import Book, IngestionJob
from book_rag_worker.config import WorkerSettings
from book_rag_worker.ingest import MAX_ATTEMPTS
from book_rag_worker.lease import take_lease
from book_rag_worker.repair import TURN_KEY, repair
from book_rag_worker.worker import build_worker

HOUR = timedelta(hours=1)
INTERVAL = 15.0


@pytest.fixture(autouse=True)
async def no_other_jobs(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        await conn.execute(delete(Book))


async def one_pass(engine: AsyncEngine, redis: Redis) -> list[uuid.UUID]:
    """A pass whose turn it is."""
    await redis.delete(TURN_KEY)
    return await repair(engine, redis, interval=INTERVAL, stuck_after=HOUR)


async def set_job(engine: AsyncEngine, job_id: uuid.UUID, **values: object) -> None:
    async with engine.begin() as conn:
        await conn.execute(update(IngestionJob).where(IngestionJob.id == job_id).values(**values))


async def running_job(engine: AsyncEngine, **values: object) -> uuid.UUID:
    """A job started two hours ago."""
    job_id = await add_job(engine)
    started = datetime.now(UTC) - 2 * HOUR
    await set_job(
        engine, job_id, **{"status": "running", "started_at": started, "attempts": 1, **values}
    )
    return job_id


async def test_a_waiting_job_without_a_message_is_sent_on_the_second_pass(
    engine: AsyncEngine, redis: Redis
) -> None:
    job_id = await add_job(engine)
    assert await one_pass(engine, redis) == []  # its message may be on its way
    assert await one_pass(engine, redis) == [job_id]


async def test_a_waiting_job_with_a_message_is_left_alone_however_old(
    engine: AsyncEngine, redis: Redis, broker: RedisContainer
) -> None:
    job_id = await add_job(engine)
    await set_job(engine, job_id, created_at=datetime.now(UTC) - 48 * HOUR)
    send_ingestion(create_queue(redis_url(broker)), job_id)
    assert [await one_pass(engine, redis) for _ in range(3)] == [[], [], []]
    assert (await job_of(engine, job_id)).status == "queued"


async def test_a_run_without_a_lease_goes_back_to_the_queue_on_the_second_pass(
    engine: AsyncEngine, redis: Redis
) -> None:
    """Also when it is older than the limit for stuck jobs: a machine that was off overnight."""
    job_id = await running_job(engine)
    assert await one_pass(engine, redis) == []
    assert (await job_of(engine, job_id)).status == "running"
    assert await one_pass(engine, redis) == [job_id]
    job = await job_of(engine, job_id)
    assert (job.status, job.stage, job.attempts) == ("queued", None, 1)
    assert job.error and "killed" in job.error


async def test_a_job_that_keeps_killing_its_worker_fails(engine: AsyncEngine, redis: Redis) -> None:
    job_id = await running_job(engine, attempts=MAX_ATTEMPTS)
    assert [await one_pass(engine, redis) for _ in range(2)] == [[], []]
    job = await job_of(engine, job_id)
    assert job.status == "failed" and job.finished_at is not None
    assert job.error and "killed" in job.error


async def test_a_job_that_moved_on_between_two_passes_is_a_new_suspect(
    engine: AsyncEngine, redis: Redis
) -> None:
    job_id = await running_job(engine)
    await one_pass(engine, redis)
    await set_job(engine, job_id, started_at=datetime.now(UTC), attempts=2)  # started again
    assert await one_pass(engine, redis) == []
    assert (await job_of(engine, job_id)).status == "running"


async def test_only_its_own_lease_protects_a_run(engine: AsyncEngine, redis: Redis) -> None:
    book_id = await add_book(engine)
    lost, live = await add_job(engine, book_id), await add_job(engine, book_id)
    now = datetime.now(UTC)
    for job_id in (lost, live):
        await set_job(engine, job_id, status="running", started_at=now, attempts=1)
    assert await take_lease(redis, book_id, live, seconds=60, renew=10)
    await one_pass(engine, redis)
    assert await one_pass(engine, redis) == [lost]
    assert (await job_of(engine, live)).status == "running"


@pytest.mark.parametrize(("progress_minutes_ago", "status"), [(1, "running"), (90, "failed")])
async def test_a_live_run_fails_only_when_it_makes_no_progress(
    engine: AsyncEngine, redis: Redis, progress_minutes_ago: int, status: str
) -> None:
    progress = datetime.now(UTC) - timedelta(minutes=progress_minutes_ago)
    job_id = await running_job(engine, progress_at=progress)
    book_id = (await job_of(engine, job_id)).book_id
    assert await take_lease(redis, book_id, job_id, seconds=60, renew=10)
    assert await one_pass(engine, redis) == []
    job = await job_of(engine, job_id)
    assert job.status == status
    assert status == "running" or (job.error and "stuck" in job.error)


async def test_finished_jobs_are_never_touched(engine: AsyncEngine, redis: Redis) -> None:
    ids = [await running_job(engine, status=s) for s in ("succeeded", "failed")]
    assert [await one_pass(engine, redis) for _ in range(2)] == [[], []]
    assert [(await job_of(engine, i)).status for i in ids] == ["succeeded", "failed"]


async def test_two_workers_share_one_pass_per_interval(engine: AsyncEngine, redis: Redis) -> None:
    """Else the second worker's pass would count as the second look at once."""
    await add_job(engine)
    assert await one_pass(engine, redis) == []
    assert await repair(engine, redis, interval=INTERVAL, stuck_after=HOUR) == []


async def test_the_worker_waits_for_a_redis_that_answers_slowly(
    engine: AsyncEngine, redis: Redis, broker: RedisContainer, database_url: str
) -> None:
    """Reading a long queue takes Redis longer than a chat request may wait for it (0.25 s)."""
    job_id = await add_job(engine)
    settings = WorkerSettings(
        database_url=database_url,
        redis_url=redis_url(broker),
        vector_store="postgres",
        embedding_provider="fake",
    )
    worker = build_worker(settings)
    assert await worker._repair() == []
    await redis.delete(TURN_KEY)
    await redis.execute_command("CLIENT", "PAUSE", "1000", "ALL")
    begin = time.perf_counter()
    assert await worker._repair() == [job_id]
    assert time.perf_counter() - begin > 0.5  # Redis was slow indeed
