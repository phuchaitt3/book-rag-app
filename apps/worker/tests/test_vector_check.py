"""The check that brings Qdrant back in line with Postgres (ADR 0020). How a worker starts it by
itself, and ends it, is in test_worker_process.py."""

import asyncio
import os
import subprocess
import sys
import time
import uuid

import pytest
from jobs_in_db import VECTOR, add_chunks, add_job, assert_same_in_both, chunk_ids
from redis.asyncio import Redis
from sqlalchemy import delete, update
from sqlalchemy.ext.asyncio import AsyncEngine
from testcontainers.community.redis import RedisContainer
from testcontainers.core.container import DockerContainer
from throwaway_db import qdrant_url, redis_url

from book_rag.providers import FakeEmbedder
from book_rag_api.models import EMBEDDING_DIM, Book, IngestionJob
from book_rag_api.vector_checks import read_check
from book_rag_api.vector_index import KEYWORD_COLLECTION, VectorIndex, VectorIndexUnavailable
from book_rag_worker import vector_check
from book_rag_worker.config import WorkerSettings
from book_rag_worker.vector_check import LEASE_KEY, Result, check, run
from book_rag_worker.vector_copy import copy_book
from book_rag_worker.worker import build_worker


@pytest.fixture(autouse=True)
async def no_books(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:  # the tests of the module share one database
        await conn.execute(delete(Book))


@pytest.fixture
def settings(
    database_url: str, broker: RedisContainer, redis: Redis, qdrant: DockerContainer
) -> WorkerSettings:
    return WorkerSettings(
        database_url=database_url,
        redis_url=redis_url(broker),
        vector_store="qdrant",
        qdrant_url=qdrant_url(qdrant),
    )


async def add_books(engine: AsyncEngine, count: int) -> list[uuid.UUID]:
    """Finished books that are in Postgres only."""
    return [await add_chunks(engine, 2) for _ in range(count)]


async def set_status(engine: AsyncEngine, job_id: uuid.UUID, status: str) -> None:
    async with engine.begin() as conn:
        await conn.execute(
            update(IngestionJob).where(IngestionJob.id == job_id).values(status=status)
        )


# --- one pass ---------------------------------------------------------------------------------


async def test_an_emptied_qdrant_is_filled_again(engine: AsyncEngine, index: VectorIndex) -> None:
    books = await add_books(engine, 3)
    assert await check(engine, index) == Result(3, 0)
    await index._client.delete_collection(
        KEYWORD_COLLECTION
    )  # a lost disk: not even the collection is left
    assert await check(engine, index) == Result(3, 0)
    for book in books:
        await assert_same_in_both(engine, index, book)
    assert await check(engine, index) == Result(0, 0)


async def test_a_pass_puts_right_every_kind_of_difference_and_leaves_the_rest(
    engine: AsyncEngine, index: VectorIndex, monkeypatch: pytest.MonkeyPatch
) -> None:
    good, missing, some_missing, too_many = await add_books(engine, 4)
    for book in (good, too_many):
        await copy_book(engine, index, book)
    await index.upsert(some_missing, [min(await chunk_ids(engine, some_missing))], [VECTOR])
    await index.upsert(too_many, [uuid.uuid4()], [VECTOR])
    deleted = uuid.uuid4()
    await index.upsert(deleted, [uuid.uuid4()], [VECTOR])
    looked_at = []

    async def copy(engine: AsyncEngine, index: VectorIndex, book_id: uuid.UUID) -> int:
        looked_at.append(book_id)
        return await copy_book(engine, index, book_id)

    monkeypatch.setattr(vector_check, "copy_book", copy)
    assert await check(engine, index) == Result(4, 0)
    assert set(looked_at) == {missing, some_missing, too_many}
    for book in (good, missing, some_missing, too_many):
        await assert_same_in_both(engine, index, book)
    assert deleted not in await index.counts()


@pytest.mark.parametrize("status", ["queued", "running", "failed"])
async def test_only_the_latest_job_decides_whether_a_book_is_checked(
    status: str, engine: AsyncEngine, index: VectorIndex
) -> None:
    [book] = await add_books(engine, 1)
    await set_status(engine, await add_job(engine, book), "succeeded")
    latest = await add_job(engine, book)  # it is being uploaded again
    await set_status(engine, latest, status)
    left = uuid.uuid4()  # its own copy removes this one
    await index.upsert(book, [left], [VECTOR])
    assert await check(engine, index, full=True) == Result(0, 0)
    assert await index.ids(book) == {left}

    await set_status(engine, latest, "succeeded")
    assert await check(engine, index) == Result(1, 0)
    await assert_same_in_both(engine, index, book)


async def test_equal_counts_with_other_ids_are_found_by_a_full_check(
    engine: AsyncEngine, index: VectorIndex
) -> None:
    [book] = await add_books(engine, 1)
    await index.upsert(book, [uuid.uuid4(), uuid.uuid4()], [VECTOR] * 2)
    assert await check(engine, index) == Result(0, 0)
    assert await check(engine, index, full=True) == Result(1, 0)
    await assert_same_in_both(engine, index, book)


@pytest.mark.parametrize("error", [ValueError("bad"), VectorIndexUnavailable("bad")])
async def test_one_bad_book_is_counted_and_does_not_stop_the_others(
    error: Exception,
    engine: AsyncEngine,
    index: VectorIndex,
    settings: WorkerSettings,
    redis: Redis,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bad, *others = await add_books(engine, 5)

    async def copy(engine: AsyncEngine, index: VectorIndex, book_id: uuid.UUID) -> int:
        if book_id == bad:
            raise error
        return await copy_book(engine, index, book_id)

    monkeypatch.setattr(vector_check, "copy_book", copy)
    assert await run(settings) == 1
    for book in others:
        await assert_same_in_both(engine, index, book)
    record = await read_check(redis)
    assert record is not None and record.out_of_step == 1
    assert time.time() - 60 < record.finished_at <= time.time()

    monkeypatch.undo()
    assert await run(settings) == 0
    record = await read_check(redis)
    assert record is not None and record.out_of_step == 0


async def test_many_books_that_fail_for_reasons_of_their_own_are_all_counted(
    engine: AsyncEngine, index: VectorIndex, monkeypatch: pytest.MonkeyPatch
) -> None:
    await add_books(engine, 5)

    async def copy(*_: object) -> int:
        raise ValueError("bad")

    monkeypatch.setattr(vector_check, "copy_book", copy)
    assert await check(engine, index) == Result(0, 5)


# --- Qdrant away ------------------------------------------------------------------------------


async def test_a_pass_that_loses_qdrant_halfway_ends_without_a_record(
    engine: AsyncEngine,
    index: VectorIndex,
    settings: WorkerSettings,
    redis: Redis,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await add_books(engine, 10)
    tried = 0

    async def copy(engine: AsyncEngine, index: VectorIndex, book_id: uuid.UUID) -> int:
        nonlocal tried
        tried += 1
        if tried > 2:
            raise VectorIndexUnavailable("gone")
        return await copy_book(engine, index, book_id)

    monkeypatch.setattr(vector_check, "copy_book", copy)
    assert await run(settings) == 1
    assert tried == 2 + vector_check.AWAY_AFTER
    assert await read_check(redis) is None
    assert await redis.get(LEASE_KEY) is None  # the next one can start at once


async def test_a_qdrant_that_comes_back_empty_after_an_outage_is_filled(
    engine: AsyncEngine,
    index: VectorIndex,
    settings: WorkerSettings,
    redis: Redis,
    qdrant: DockerContainer,
) -> None:
    books = await add_books(engine, 2)
    assert await run(settings) == 0
    before = await read_check(redis)
    await index._client.delete_collection(KEYWORD_COLLECTION)
    qdrant.get_wrapped_container().kill()
    try:
        assert await run(settings) == 1
        assert await read_check(redis) == before  # so the age of the last check grows
    finally:
        qdrant.get_wrapped_container().start()
    async with asyncio.timeout(30):
        while await run(settings) != 0:  # noqa: ASYNC110
            await asyncio.sleep(0.5)
    after = await read_check(redis)
    assert before is not None and after is not None and after.finished_at > before.finished_at
    for book in books:
        await assert_same_in_both(engine, index, book)


# --- several checks ---------------------------------------------------------------------------


async def test_only_one_of_two_checks_runs_at_once(
    engine: AsyncEngine, index: VectorIndex, settings: WorkerSettings
) -> None:
    books = await add_books(engine, 3)
    assert sorted(await asyncio.gather(run(settings), run(settings))) == [0, 1]
    for book in books:
        await assert_same_in_both(engine, index, book)


async def test_workers_take_turns(
    engine: AsyncEngine, index: VectorIndex, settings: WorkerSettings, redis: Redis
) -> None:
    [first] = await add_books(engine, 1)
    assert await run(settings, every=2) == 0
    await assert_same_in_both(engine, index, first)
    record = await read_check(redis)
    [second] = await add_books(engine, 1)
    assert await run(settings, every=2) == 0  # another worker, too early
    assert await index.count(second) == 0 and await read_check(redis) == record
    await asyncio.sleep(2)
    assert await run(settings, every=2) == 0
    await assert_same_in_both(engine, index, second)


async def test_a_check_that_lost_its_lease_stops_without_a_record(
    engine: AsyncEngine,
    index: VectorIndex,
    settings: WorkerSettings,
    redis: Redis,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The machine was paused, and another worker began a check meanwhile."""
    await add_books(engine, 1)

    async def copy(*_: object) -> int:
        await redis.set(LEASE_KEY, "another")
        await asyncio.sleep(60)
        return 0

    monkeypatch.setattr(vector_check, "copy_book", copy)
    monkeypatch.setattr(vector_check, "LEASE_RENEW", 0.1)
    async with asyncio.timeout(20):
        assert await run(settings) == 1
    assert await read_check(redis) is None
    assert await redis.get(LEASE_KEY) == b"another"


# --- as a program -----------------------------------------------------------------------------


async def test_the_command_fills_qdrant_and_says_so(
    engine: AsyncEngine, index: VectorIndex, settings: WorkerSettings, redis: Redis
) -> None:
    books = await add_books(engine, 2)
    environment = {
        "DATABASE_URL": settings.database_url,
        "REDIS_URL": settings.redis_url,
        "QDRANT_URL": settings.qdrant_url,
        "VECTOR_STORE": "postgres",  # it fills Qdrant before the switch
    }
    done = await asyncio.to_thread(
        subprocess.run,
        [sys.executable, "-m", "book_rag_worker.vector_check", "--full"],
        env={**os.environ, **environment},
        capture_output=True,
        text=True,
        timeout=60,
    )
    output = done.stdout + done.stderr
    assert done.returncode == 0, output
    assert "2 books put right, 0 still out of step" in output
    for book in books:
        await assert_same_in_both(engine, index, book)
    assert await read_check(redis) is not None


async def test_a_worker_runs_one_check_at_a_time_and_can_end_it(
    index: VectorIndex, settings: WorkerSettings, redis: Redis, qdrant: DockerContainer
) -> None:
    worker = build_worker(settings, embedder=FakeEmbedder(EMBEDDING_DIM))
    qdrant.get_wrapped_container().pause()  # so the check waits
    try:
        worker.start_check()
        first = worker._check
        assert first is not None
        async with asyncio.timeout(30):
            while await redis.get(LEASE_KEY) is None:  # noqa: ASYNC110
                await asyncio.sleep(0.1)
        worker.start_check()
        assert worker._check is first
        worker.end_check()
        assert first.poll() is not None
        worker.end_check()  # nothing left to end
    finally:
        worker.end_check()
        qdrant.get_wrapped_container().unpause()
