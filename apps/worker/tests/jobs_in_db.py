"""What the worker's tests share: books and jobs in the database, and reading them back."""

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from book_rag_api.auth import DEV_OWNER
from book_rag_api.jobs import enqueue_ingestion
from book_rag_api.models import EMBEDDING_DIM, Book, Chunk, IngestionJob
from book_rag_api.vector_index import VectorIndex

VECTOR = [1.0] + [0.0] * (EMBEDDING_DIM - 1)


async def add_book(engine: AsyncEngine, storage_key: str = "book.pdf") -> uuid.UUID:
    async with AsyncSession(engine) as session:
        book = Book(title="Sách thử", storage_key=storage_key, owner_id=DEV_OWNER)
        session.add(book)
        await session.flush()
        book_id = book.id
        await session.commit()
        return book_id


async def add_chunks(
    engine: AsyncEngine, count: int, book_id: uuid.UUID | None = None
) -> uuid.UUID:
    """Embedded chunks, of a new book unless one is given."""
    book_id = book_id or await add_book(engine)
    async with engine.begin() as conn:
        await conn.execute(
            Chunk.__table__.insert(),  # type: ignore[attr-defined]
            [
                {"book_id": book_id, "ordinal": i, "text": f"text {i}", "embedding": VECTOR}
                for i in range(count)
            ],
        )
    return book_id


async def add_job(engine: AsyncEngine, book_id: uuid.UUID | None = None) -> uuid.UUID:
    """A waiting job without a message, of a new book unless one is given."""
    return await enqueue_ingestion(engine, None, book_id or await add_book(engine))


async def job_of(engine: AsyncEngine, job_id: uuid.UUID) -> IngestionJob:
    async with AsyncSession(engine) as session:
        job = await session.get(IngestionJob, job_id)
        assert job is not None
        return job


async def chunk_state(engine: AsyncEngine, book_id: uuid.UUID) -> tuple[list[int], int]:
    """The chunk ordinals of a book, and how many of them still have no embedding."""
    async with AsyncSession(engine) as session:
        rows = (
            await session.execute(
                select(Chunk.ordinal, Chunk.embedding.is_(None)).where(Chunk.book_id == book_id)
            )
        ).all()
    return sorted(r[0] for r in rows), sum(1 for r in rows if r[1])


async def chunk_ids(engine: AsyncEngine, book_id: uuid.UUID) -> set[uuid.UUID]:
    async with AsyncSession(engine) as session:
        return set(await session.scalars(select(Chunk.id).where(Chunk.book_id == book_id)))


async def assert_same_in_both(engine: AsyncEngine, index: VectorIndex, book_id: uuid.UUID) -> None:
    ids = await chunk_ids(engine, book_id)
    assert ids
    assert await index.ids(book_id) == ids
