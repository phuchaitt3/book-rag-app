"""A reader deletes a book while the worker is processing it (#537)."""

import logging
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from pathlib import Path

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from test_read_pages import make_book_pdf

from book_rag.providers import FakeEmbedder
from book_rag.reading import FakePageReader
from book_rag_api.auth import DEV_OWNER
from book_rag_api.jobs import enqueue_ingestion
from book_rag_api.models import EMBEDDING_DIM, Book, Chunk, IngestionJob, PageRead, Section
from book_rag_worker import ingest
from book_rag_worker.__main__ import init_schema
from book_rag_worker.config import WorkerSettings
from book_rag_worker.storage import LocalStorage
from book_rag_worker.worker import Worker, build_worker


class DeletingEmbedder(FakeEmbedder):
    """Deletes the book while the first batch is being embedded, and counts the batches."""

    def __init__(self) -> None:
        super().__init__(EMBEDDING_DIM)
        self.calls = 0
        self.on_first_call: Callable[[], Awaitable[None]] | None = None

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        self.calls += 1
        if self.calls == 1 and self.on_first_call is not None:
            await self.on_first_call()
        return await super().embed(texts)


@pytest.fixture
def embedder() -> DeletingEmbedder:
    return DeletingEmbedder()


@pytest.fixture
async def worker(
    database_url: str, storage: Path, embedder: DeletingEmbedder
) -> AsyncIterator[Worker]:
    settings = WorkerSettings(database_url=database_url, storage_dir=storage, embed_batch_size=1)
    w = build_worker(settings, embedder=embedder)
    await init_schema(w)
    async with w.app.open_async():
        yield w
    await w.engine.dispose()


async def add_book(engine: AsyncEngine) -> uuid.UUID:
    async with AsyncSession(engine) as session:
        book = Book(title="Sách thử", storage_key="book.pdf", owner_id=DEV_OWNER)
        session.add(book)
        await session.flush()
        book_id = book.id
        await session.commit()
        return book_id


async def delete_book(engine: AsyncEngine, book_id: uuid.UUID) -> None:
    """The statement of the API's DELETE /books/{book_id}."""
    async with AsyncSession(engine) as session:
        await session.execute(delete(Book).where(Book.id == book_id))
        await session.commit()


async def rows_left(engine: AsyncEngine, book_id: uuid.UUID) -> int:
    async with AsyncSession(engine) as session:
        counts = [
            await session.scalar(
                select(func.count()).select_from(model).where(model.book_id == book_id)
            )
            for model in (Section, Chunk, IngestionJob, PageRead)
        ]
    return sum(n or 0 for n in counts)


async def run_queue(w: Worker) -> None:
    await w.app.run_worker_async(wait=False, install_signal_handlers=False)


async def test_embedding_stops_when_the_book_is_deleted(
    worker: Worker, embedder: DeletingEmbedder, caplog: pytest.LogCaptureFixture
) -> None:
    book_id = await add_book(worker.engine)
    await enqueue_ingestion(worker.engine, worker.app, book_id)
    embedder.on_first_call = lambda: delete_book(worker.engine, book_id)
    with caplog.at_level(logging.INFO, logger="book_rag_worker.ingest"):
        await run_queue(worker)

    assert embedder.calls == 1  # the other chunks are not embedded for a book that is gone
    assert await rows_left(worker.engine, book_id) == 0
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


@pytest.mark.parametrize("when", ["queued", "parsing"])
async def test_nothing_is_stored_when_the_book_is_deleted_before_the_chunks(
    worker: Worker,
    embedder: DeletingEmbedder,
    storage: Path,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
    when: str,
) -> None:
    book_id = await add_book(worker.engine)
    await enqueue_ingestion(worker.engine, worker.app, book_id)
    if when == "queued":
        await delete_book(worker.engine, book_id)
    else:
        set_stage = ingest._set_stage

        async def deleting(engine: AsyncEngine, job_id: uuid.UUID, stage: str) -> None:
            if stage == "chunk":
                await delete_book(engine, book_id)
            await set_stage(engine, job_id, stage)

        monkeypatch.setattr(ingest, "_set_stage", deleting)
    with caplog.at_level(logging.INFO, logger="book_rag_worker.ingest"):
        await run_queue(worker)

    assert LocalStorage(storage).read("book.pdf")  # the worker never writes or removes the PDF
    assert embedder.calls == 0
    assert await rows_left(worker.engine, book_id) == 0
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


async def test_reading_scanned_pages_stops_when_the_book_is_deleted(
    worker: Worker, monkeypatch: pytest.MonkeyPatch
) -> None:
    book_id = await add_book(worker.engine)
    job_id = await enqueue_ingestion(worker.engine, worker.app, book_id)
    set_pages_read = ingest._set_pages_read

    async def deleting(engine: AsyncEngine, job_id: uuid.UUID, count: int) -> None:
        await set_pages_read(engine, job_id, count)
        await delete_book(engine, book_id)  # just before the first page is read

    monkeypatch.setattr(ingest, "_set_pages_read", deleting)
    read: list[int] = []

    def page_text(number: int) -> str:
        read.append(number)
        return "Trang quét"

    embedder = DeletingEmbedder()
    pdf = make_book_pdf("sss")
    await ingest.run_ingestion(
        worker.engine, job_id, lambda _key: pdf, embedder, page_reader=FakePageReader(page_text)
    )

    assert len(read) == 1  # one page of three
    assert embedder.calls == 0
    assert await rows_left(worker.engine, book_id) == 0
