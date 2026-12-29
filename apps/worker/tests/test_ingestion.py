import uuid
from collections.abc import Sequence
from pathlib import Path

import pytest
from httpx import ASGITransport, AsyncClient
from jobs_in_db import add_book, add_job, chunk_state, job_of
from redis.asyncio import Redis
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from book_rag.providers import FakeEmbedder
from book_rag_api.auth import DEV_OWNER, DEV_USER_HEADER
from book_rag_api.config import Settings
from book_rag_api.main import create_app
from book_rag_api.models import EMBEDDING_DIM, Book, Chunk, Section
from book_rag_api.retrieval import QdrantChunkSearcher
from book_rag_api.vector_index import VectorIndex
from book_rag_worker.config import WorkerSettings
from book_rag_worker.ingest import MAX_ATTEMPTS
from book_rag_worker.storage import LocalStorage
from book_rag_worker.worker import Worker, build_worker

pytestmark = pytest.mark.usefixtures("app_qdrant")


def make_worker(storage: Path, embedder: FakeEmbedder) -> Worker:
    settings = WorkerSettings(storage_dir=storage, embed_batch_size=4)
    return build_worker(settings, embedder=embedder)


@pytest.fixture
def worker(storage: Path) -> Worker:
    return make_worker(storage, FakeEmbedder(EMBEDDING_DIM))


async def test_job_runs_and_progress_is_readable_through_the_api(
    worker: Worker, engine: AsyncEngine, redis: Redis, database_url: str, app_qdrant: str
) -> None:
    book_id = await add_book(engine)
    job_id = await add_job(engine, book_id)

    app = create_app(Settings(environment="test", database_url=database_url))
    transport = ASGITransport(app=app)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(
            transport=transport, base_url="http://test", headers={DEV_USER_HEADER: DEV_OWNER}
        ) as client,
    ):
        queued = (await client.get(f"/ingestion-jobs/{job_id}")).json()
        assert queued["status"] == "queued"

        await worker.run_job(engine, redis, job_id)

        done = (await client.get(f"/ingestion-jobs/{job_id}")).json()
        missing = await client.get(f"/ingestion-jobs/{uuid.uuid4()}")
    assert missing.status_code == 404
    assert done["status"] == "succeeded"
    assert done["stage"] is None
    assert done["error"] is None
    assert done["chunks_total"] >= 3
    assert done["chunks_embedded"] == done["chunks_total"]

    async with AsyncSession(engine) as session:
        book = await session.get(Book, book_id)
        assert book is not None
        assert book.page_count == 3
        sections = (
            (await session.execute(select(Section).where(Section.book_id == book_id)))
            .scalars()
            .all()
        )
        chunks = (
            (await session.execute(select(Chunk).where(Chunk.book_id == book_id))).scalars().all()
        )
    by_title = {s.title: s for s in sections}
    assert [s.ordinal for s in sorted(sections, key=lambda s: s.ordinal)] == [0, 1, 2]
    assert by_title["1.1 Mở đầu"].parent_id == by_title["Chương 1"].id
    assert by_title["Chương 2"].parent_id is None
    assert sorted(c.ordinal for c in chunks) == list(range(len(chunks)))
    assert all(c.embedding is not None and c.section_id is not None for c in chunks)
    # The upload also filled Qdrant.
    index = VectorIndex(app_qdrant)
    searcher = QdrantChunkSearcher(async_sessionmaker(engine), index)
    async with AsyncSession(engine) as session:
        owner = await session.scalar(select(Book.owner_id).where(Book.id == book_id))
    assert owner is not None
    found = await searcher.text_search([book_id], chunks[0].text, 30, owner_id=owner)
    await index.aclose()
    assert chunks[0].id in {c.id for c in found}
    assert {c.section_path for c in chunks} == {
        "Chương 1",
        "Chương 1 > 1.1 Mở đầu",
        "Chương 2",
    }


async def test_rerun_replaces_chunks_instead_of_duplicating(
    worker: Worker, engine: AsyncEngine, redis: Redis
) -> None:
    book_id = await add_book(engine)
    for _ in range(2):
        await worker.run_job(engine, redis, await add_job(engine, book_id))

    ordinals, missing = await chunk_state(engine, book_id)
    assert ordinals == list(range(len(ordinals))) and missing == 0


async def test_a_finished_job_does_not_run_again(
    engine: AsyncEngine, redis: Redis, storage: Path
) -> None:
    """A message may come twice, for example when it is delivered again during a long run."""
    embedder = FlakyEmbedder(failures=0)
    worker = make_worker(storage, embedder)
    job_id = await add_job(engine)
    await worker.run_job(engine, redis, job_id)
    calls = embedder.calls
    assert await worker.run_job(engine, redis, job_id) is None
    assert embedder.calls == calls > 0
    assert (await job_of(engine, job_id)).attempts == 1


def test_storage_refuses_keys_outside_its_directory(tmp_path: Path) -> None:
    (tmp_path / "root").mkdir()
    (tmp_path / "secret.txt").write_text("x")
    storage = LocalStorage(tmp_path / "root")
    with pytest.raises(ValueError, match="outside"):
        storage.read("../secret.txt")


class FlakyEmbedder(FakeEmbedder):
    """Fails with a connection error for the first `failures` calls, then works."""

    def __init__(self, failures: int) -> None:
        super().__init__(EMBEDDING_DIM)
        self.failures = failures
        self.calls = 0

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        self.calls += 1
        if self.calls <= self.failures:
            raise ConnectionRefusedError("ollama is down")
        return await super().embed(texts)


async def test_a_transient_embedder_error_is_retried_and_succeeds(
    engine: AsyncEngine, redis: Redis, storage: Path
) -> None:
    worker = make_worker(storage, FlakyEmbedder(failures=1))
    book_id = await add_book(engine)
    job_id = await add_job(engine, book_id)

    # The first run fails; the job goes back to the queue with a note.
    assert await worker.run_job(engine, redis, job_id) == 3.0
    job = await job_of(engine, job_id)
    assert (job.status, job.error, job.stage) == (
        "queued",
        "retrying after ConnectionRefusedError: ollama is down",
        None,
    )

    assert await worker.run_job(engine, redis, job_id) is None
    job = await job_of(engine, job_id)
    assert (job.status, job.error, job.attempts) == ("succeeded", None, 2)
    ordinals, missing = await chunk_state(engine, book_id)
    assert ordinals and missing == 0


async def test_a_transient_error_that_never_clears_fails_after_the_retries(
    engine: AsyncEngine, redis: Redis, storage: Path
) -> None:
    embedder = FlakyEmbedder(failures=100)
    worker = make_worker(storage, embedder)
    job_id = await add_job(engine)

    waits = [await worker.run_job(engine, redis, job_id) for _ in range(MAX_ATTEMPTS + 2)]

    assert waits == [3.0, 9.0, None, None, None]
    job = await job_of(engine, job_id)
    assert job.status == "failed" and job.finished_at is not None
    assert job.error and "ConnectionRefusedError" in job.error
    assert embedder.calls == MAX_ATTEMPTS


async def test_a_bad_pdf_fails_at_once_without_retrying(
    worker: Worker, engine: AsyncEngine, redis: Redis
) -> None:
    job_id = await add_job(engine, await add_book(engine, "broken.pdf"))

    assert await worker.run_job(engine, redis, job_id) is None

    job = await job_of(engine, job_id)
    assert (job.status, job.attempts) == ("failed", 1)
    assert job.error and job.finished_at is not None
