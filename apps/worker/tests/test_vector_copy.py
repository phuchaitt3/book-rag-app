"""The copy of a book's vectors to Qdrant at the end of its upload (ADR 0020), and what happens
when Qdrant or Postgres is killed in the middle of it. A killed worker is in test_worker_process.py.
"""

import asyncio
import uuid
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path

import pytest
from jobs_in_db import (
    VECTOR,
    add_book,
    add_chunks,
    add_job,
    assert_same_in_both,
    chunk_ids,
    chunk_state,
    job_of,
)
from redis.asyncio import Redis
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncEngine
from testcontainers.community.postgres import PostgresContainer
from testcontainers.core.container import DockerContainer
from throwaway_db import qdrant_url

from book_rag.providers import FakeEmbedder
from book_rag_api.models import EMBEDDING_DIM, Book, Chunk, IngestionJob
from book_rag_api.vector_index import KEYWORD_COLLECTION, VectorIndex, VectorIndexUnavailable
from book_rag_worker import ingest, vector_copy
from book_rag_worker.config import WorkerSettings
from book_rag_worker.vector_copy import copy_book
from book_rag_worker.worker import Worker, build_worker


async def test_a_keyword_collection_gets_each_chunks_words(
    engine: AsyncEngine, qdrant: DockerContainer
) -> None:
    book_id = await add_chunks(engine, 3)
    index = VectorIndex(qdrant_url(qdrant), keywords=True)
    try:
        await index.ensure()
        assert await copy_book(engine, index, book_id) == 3
        points, _ = await index._client.scroll("chunks_words", limit=10, with_payload=True)
        async with engine.connect() as connection:
            texts = dict((await connection.execute(select(Chunk.id, Chunk.text))).all())
        for point in points:
            chunk = texts[uuid.UUID(str(point.id))]
            words = set((point.payload or {})["words"].split())
            assert {w.lower() for w in chunk.split() if w.isalpha()} <= words
            assert not any(w.startswith("bk") for w in words)
    finally:
        await index.aclose()


class CountingEmbedder(FakeEmbedder):
    calls = 0

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        self.calls += 1
        return await super().embed(texts)


@pytest.fixture
def embedder() -> CountingEmbedder:
    return CountingEmbedder(EMBEDDING_DIM)


@pytest.fixture
def worker(storage: Path, qdrant: DockerContainer, embedder: CountingEmbedder) -> Worker:
    return build_worker(
        WorkerSettings(
            storage_dir=storage,
            embed_batch_size=2,
            vector_store="qdrant",
            qdrant_url=qdrant_url(qdrant),
        ),
        embedder=embedder,
    )


Between = Callable[[], Awaitable[object]]


@pytest.fixture
def after_two(monkeypatch: pytest.MonkeyPatch) -> Callable[[Between], None]:
    """The copy writes one vector at a time, and after the second one something happens, once."""

    def install(happens: Between) -> None:
        write = VectorIndex.upsert
        written = 0

        async def upsert(
            self: VectorIndex,
            book_id: uuid.UUID,
            ids: Sequence[uuid.UUID],
            vectors: Sequence[Sequence[float]],
            words: Sequence[str] | None = None,
        ) -> None:
            nonlocal written
            await write(self, book_id, ids, vectors, words)
            written += 1
            if written == 2:
                await happens()

        monkeypatch.setattr(vector_copy, "BATCH", 1)
        monkeypatch.setattr(ingest, "COPY_PAUSE", 0.2)
        monkeypatch.setattr(VectorIndex, "upsert", upsert)

    return install


async def back_after(container: DockerContainer, seconds: float) -> None:
    await asyncio.sleep(seconds)
    await asyncio.to_thread(container.get_wrapped_container().start)


# --- one book ---------------------------------------------------------------------------------


async def test_a_copy_writes_what_is_missing_and_removes_what_is_old(
    engine: AsyncEngine, index: VectorIndex
) -> None:
    book, other = await add_chunks(engine, 5), await add_chunks(engine, 3)
    assert await copy_book(engine, index, other) == 3
    present = sorted(await chunk_ids(engine, book))[:2]
    await index.upsert(book, [*present, uuid.uuid4(), uuid.uuid4()], [VECTOR] * 4)
    assert await copy_book(engine, index, book) == 3 + 2
    await assert_same_in_both(engine, index, book)
    await assert_same_in_both(engine, index, other)
    assert await copy_book(engine, index, book) == 0


async def test_a_copy_of_a_book_that_is_gone_removes_its_vectors(
    engine: AsyncEngine, index: VectorIndex
) -> None:
    book = await add_chunks(engine, 4)
    await copy_book(engine, index, book)
    async with engine.begin() as conn:
        await conn.execute(delete(Book).where(Book.id == book))
    assert await copy_book(engine, index, book) == 4
    assert await index.count(book) == 0


async def test_a_copy_larger_than_every_batch(
    engine: AsyncEngine, index: VectorIndex, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("book_rag_api.vector_index.ID_PAGE", 10)
    monkeypatch.setattr(vector_copy, "BATCH", 7)
    book = await add_chunks(engine, 33)
    assert await copy_book(engine, index, book) == 33
    await assert_same_in_both(engine, index, book)
    async with engine.begin() as conn:
        await conn.execute(delete(Chunk).where(Chunk.book_id == book))
    assert await copy_book(engine, index, book) == 33
    assert await index.count(book) == 0


async def test_two_copies_of_one_book_at_once_do_no_harm(
    engine: AsyncEngine, index: VectorIndex, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(vector_copy, "BATCH", 5)
    book = await add_chunks(engine, 40)
    await asyncio.gather(*(copy_book(engine, index, book) for _ in range(4)))
    await assert_same_in_both(engine, index, book)


async def test_an_old_copy_cannot_remove_the_vectors_of_a_newer_run(
    engine: AsyncEngine, index: VectorIndex, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A run that was given up may still be copying when the next one has replaced the chunks."""
    book = await add_chunks(engine, 4)
    await copy_book(engine, index, book)
    read = vector_copy.read_rows

    async def read_after_a_rerun(*args: object) -> object:
        monkeypatch.setattr(vector_copy, "read_rows", read)
        async with engine.begin() as conn:
            await conn.execute(delete(Chunk).where(Chunk.book_id == book))
        await add_chunks(engine, 4, book)
        await copy_book(engine, index, book)  # the newer run, from start to end
        return await read(*args)  # type: ignore[arg-type]

    monkeypatch.setattr(vector_copy, "read_rows", read_after_a_rerun)
    await copy_book(engine, index, book)
    await assert_same_in_both(engine, index, book)


# --- at the end of an upload ------------------------------------------------------------------


async def test_an_upload_ends_with_its_vectors_in_both_stores(
    engine: AsyncEngine,
    redis: Redis,
    index: VectorIndex,
    worker: Worker,
    after_two: Callable[[Between], None],
) -> None:
    job_id = await add_job(engine)
    during: list[tuple[str, str | None]] = []

    async def look() -> None:
        job = await job_of(engine, job_id)
        during.append((job.status, job.stage))

    after_two(look)
    await worker.run_job(engine, redis, job_id)
    job = await job_of(engine, job_id)
    assert (job.status, job.error) == ("succeeded", None)
    assert during == [("running", "copy")]  # so the book cannot be asked about yet
    await assert_same_in_both(engine, index, job.book_id)


async def test_a_rerun_replaces_the_vectors_of_the_run_before(
    engine: AsyncEngine, redis: Redis, index: VectorIndex, worker: Worker
) -> None:
    job_id = await add_job(engine)
    await worker.run_job(engine, redis, job_id)
    book_id = (await job_of(engine, job_id)).book_id
    before = await index.ids(book_id)
    async with engine.begin() as conn:
        await conn.execute(update(IngestionJob).values(status="queued"))
    await worker.run_job(engine, redis, job_id)
    await assert_same_in_both(engine, index, book_id)
    assert not before & await index.ids(book_id)


async def test_an_upload_waits_for_a_qdrant_killed_during_the_copy(
    engine: AsyncEngine,
    redis: Redis,
    index: VectorIndex,
    worker: Worker,
    embedder: CountingEmbedder,
    qdrant: DockerContainer,
    after_two: Callable[[Between], None],
) -> None:
    job_id = await add_job(engine)
    back: list[asyncio.Task[None]] = []

    async def kill() -> None:
        await asyncio.to_thread(qdrant.get_wrapped_container().kill)
        back.append(asyncio.create_task(back_after(qdrant, 6)))

    after_two(kill)
    await worker.run_job(engine, redis, job_id)
    await back[0]
    job = await job_of(engine, job_id)
    assert (job.status, job.attempts) == ("succeeded", 1)
    assert embedder.calls == 3  # nothing was embedded twice
    await assert_same_in_both(engine, index, job.book_id)


async def test_an_upload_notices_a_qdrant_that_was_emptied_during_the_copy(
    engine: AsyncEngine,
    redis: Redis,
    index: VectorIndex,
    worker: Worker,
    after_two: Callable[[Between], None],
) -> None:
    """Its later writes are all confirmed, so only the count at the end shows the loss."""
    job_id = await add_job(engine)

    async def empty() -> None:
        await index._client.delete_collection(KEYWORD_COLLECTION)
        await index.ensure()

    after_two(empty)
    await worker.run_job(engine, redis, job_id)
    job = await job_of(engine, job_id)
    assert (job.status, job.attempts) == ("succeeded", 1)
    await assert_same_in_both(engine, index, job.book_id)


@pytest.mark.parametrize("how", ["kill", "stop"])
async def test_an_upload_waits_for_a_postgres_that_goes_away_during_the_copy(
    how: str,
    engine: AsyncEngine,
    redis: Redis,
    index: VectorIndex,
    worker: Worker,
    embedder: CountingEmbedder,
    database: PostgresContainer,
    after_two: Callable[[Between], None],
) -> None:
    job_id = await add_job(engine)
    back: list[asyncio.Task[None]] = []

    async def end() -> None:
        await asyncio.to_thread(getattr(database.get_wrapped_container(), how))
        back.append(asyncio.create_task(back_after(database, 4)))

    after_two(end)
    await worker.run_job(engine, redis, job_id)
    await back[0]
    job = await job_of(engine, job_id)
    assert (job.status, job.attempts) == ("succeeded", 1)
    assert embedder.calls == 3
    ordinals, missing = await chunk_state(engine, job.book_id)
    assert (ordinals, missing) == (list(range(len(ordinals))), 0)
    await assert_same_in_both(engine, index, job.book_id)


async def test_a_book_deleted_during_the_copy_ends_the_upload(
    engine: AsyncEngine,
    redis: Redis,
    index: VectorIndex,
    worker: Worker,
    after_two: Callable[[Between], None],
) -> None:
    book_id = await add_book(engine)
    job_id = await add_job(engine, book_id)

    async def delete_it() -> None:
        async with engine.begin() as conn:
            await conn.execute(delete(Book).where(Book.id == book_id))

    after_two(delete_it)
    assert await worker.run_job(engine, redis, job_id) is None
    # What the copy had written by then is left; the regular check removes it.
    assert await index.count(book_id) == 2
    assert await copy_book(engine, index, book_id) == 2


async def test_a_qdrant_that_stays_away_costs_one_attempt(
    engine: AsyncEngine, redis: Redis, storage: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ingest, "COPY_PATIENCE", 1.0)
    monkeypatch.setattr(ingest, "COPY_PAUSE", 0.1)
    settings = WorkerSettings(
        storage_dir=storage, vector_store="qdrant", qdrant_url="http://127.0.0.1:1"
    )
    worker = build_worker(settings, embedder=FakeEmbedder(EMBEDDING_DIM))
    job_id = await add_job(engine)
    assert await worker.run_job(engine, redis, job_id) == ingest.RETRY_WAIT_BASE
    job = await job_of(engine, job_id)
    assert (job.status, job.attempts) == ("queued", 1)
    assert job.error and VectorIndexUnavailable.__name__ in job.error


async def test_an_error_that_waiting_cannot_mend_fails_the_job_at_once(
    engine: AsyncEngine, storage: Path
) -> None:
    tries = 0

    async def copy(_: uuid.UUID) -> None:
        nonlocal tries
        tries += 1
        raise ValueError("wrong size")

    job_id = await add_job(engine)
    embedder = FakeEmbedder(EMBEDDING_DIM)
    await ingest.run_ingestion(
        engine, job_id, lambda key: (storage / key).read_bytes(), embedder, copy=copy
    )
    job = await job_of(engine, job_id)
    assert (job.status, job.stage, job.error, tries) == (
        "failed",
        "copy",
        "ValueError: wrong size",
        1,
    )
