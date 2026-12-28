"""Bring a book's vectors in Qdrant in line with its chunks in Postgres (ADR 0020).

One function serves the upload, the repair and the move. It compares ids and writes only what
differs, so an interrupted copy goes on where it stopped.

It needs no lock. A chunk's row is always written before its point, and an id is never used twice.
Qdrant is read first, so a point that has no row a moment later belongs to a chunk that is gone.
"""

import asyncio
import logging
from collections.abc import Sequence
from typing import Any
from uuid import UUID

from sqlalchemy import Row, Select, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from book_rag_api.lexical import words_of_chunk
from book_rag_api.models import Chunk
from book_rag_api.vector_index import VectorIndex, VectorIndexUnavailable

log = logging.getLogger(__name__)

BATCH = 500  # vectors read and written at once, as in the test of docs/benchmarks/qdrant-compare.md
# Seconds for one read. A database that never answers must not hold a copy for ever.
READ_TIMEOUT = 120.0


async def read_rows(engine: AsyncEngine, query: Select[Any]) -> Sequence[Row[Any]]:
    """Gives the connection back at once: a job has only one, and Qdrant may take its time."""
    async with asyncio.timeout(READ_TIMEOUT), AsyncSession(engine) as session:
        rows: Sequence[Row[Any]] = (await session.execute(query)).all()
        return rows


async def copy_book(engine: AsyncEngine, index: VectorIndex, book_id: UUID) -> int:
    """Afterwards both stores hold the same chunks of this book. Returns how many points were
    written or removed. A book that is gone from Postgres loses its points.

    Raises `VectorIndexUnavailable` when Qdrant is away or has lost points meanwhile, and database
    errors as they come; calling again goes on from there.
    """
    there = await index.ids(book_id)  # before Postgres, see above
    rows = await read_rows(
        engine, select(Chunk.id).where(Chunk.book_id == book_id, Chunk.embedding.is_not(None))
    )
    here = {id_ for (id_,) in rows}
    leftover, missing = there - here, sorted(here - there)
    await index.remove(leftover)
    written = 0
    for start in range(0, len(missing), BATCH):
        columns: list[Any] = [Chunk.id, Chunk.embedding]
        if index.keywords:
            columns.append(words_of_chunk().label("words"))
        batch = await read_rows(
            engine, select(*columns).where(Chunk.id.in_(missing[start : start + BATCH]))
        )
        if batch:  # empty when the chunks were deleted meanwhile
            await index.upsert(
                book_id,
                [r.id for r in batch],
                [r.embedding for r in batch],
                [r.words for r in batch] if index.keywords else None,
            )
            written += len(batch)
    # Every write was confirmed, but a Qdrant that lost its disk halfway confirms the later ones.
    expected = len(there & here) + written
    count = await index.count(book_id)
    if count < expected:
        raise VectorIndexUnavailable(
            f"Qdrant holds {count} vectors of book {book_id} after a copy of {expected}"
        )
    if leftover or written:
        log.info(
            "book %s: %s vectors copied to Qdrant, %s old ones removed",
            book_id,
            written,
            len(leftover),
        )
    return len(leftover) + written
