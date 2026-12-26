import logging
import re
from collections.abc import Iterable, Sequence
from typing import Any
from uuid import UUID

from sqlalchemy import Row, exists, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from book_rag.retrieval import RetrievedChunk
from book_rag_api.lexical import SEARCH_SETTINGS, search_statement
from book_rag_api.models import Book, Chunk
from book_rag_api.vector_index import VectorIndex, VectorIndexUnavailable

log = logging.getLogger(__name__)

_WORD = re.compile(r"\w+")

# pgvector 0.8 added iterative index scans; the setting does not exist before that.
_ITERATIVE_SCAN_MIN_VERSION = (0, 8)

# What an answer is built from. A whole `Chunk` would also load its vector of 1,024 numbers, which
# nothing reads and which was over half of the app's work per search (#506).
_FOUND_COLUMNS = (Chunk.id, Chunk.text, Chunk.page, Chunk.section_path, Chunk.book_id)


def supports_iterative_scan(version: str | None) -> bool:
    """Whether an `extversion` of pgvector (for example `0.8.0`, `0.8.0-dev`) is 0.8 or newer."""
    parts = tuple(int(p) for p in re.findall(r"\d+", version or "")[:2])
    return parts >= _ITERATIVE_SCAN_MIN_VERSION


def _found(rows: Iterable[Row[Any]]) -> list[RetrievedChunk]:
    return [
        RetrievedChunk(
            id=r.id, text=r.text, page=r.page, section_path=r.section_path, book_id=r.book_id
        )
        for r in rows
    ]


class SqlChunkSearcher:
    """Searches the `chunks` table: pgvector cosine distance and BM25 keyword rank."""

    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions
        self._iterative_scan: bool | None = None  # cached once the extension reports a version
        self._warned_missing = False

    async def vector_search(
        self, book_ids: Sequence[UUID], embedding: Sequence[float], limit: int, *, owner_id: str
    ) -> list[RetrievedChunk]:
        stmt = (
            select(*_FOUND_COLUMNS)
            .join(Book, Book.id == Chunk.book_id)
            .where(
                Chunk.book_id.in_(book_ids),
                Book.owner_id == owner_id,
                Chunk.embedding.is_not(None),
            )
            .order_by(Chunk.embedding.cosine_distance(list(embedding)))
            .limit(limit)
        )
        iterative_scan = await self._supports_iterative_scan()
        async with self._sessions() as session:
            if iterative_scan:
                # With a `book_id` filter the HNSW index alone can return few or no rows,
                # because it keeps only about `hnsw.ef_search` candidates before the filter.
                # The walk is bounded by `hnsw.max_scan_tuples` (20,000 by default), so it
                # covers today's corpus, not millions of chunks (see ADR 0002).
                # `LOCAL` lasts for this transaction, so it also holds behind a pooler.
                await session.execute(text("SET LOCAL hnsw.iterative_scan = strict_order"))
            return _found(await session.execute(stmt))

    async def text_search(
        self, book_ids: Sequence[UUID], query: str, limit: int, *, owner_id: str
    ) -> list[RetrievedChunk]:
        """BM25 over the index that all chunks share (ADR 0012).

        Scores of different books are comparable, so several books give one list, best match
        first, whichever book it is in.
        """
        if not _WORD.search(query):
            return []
        async with self._sessions() as session:
            await session.execute(SEARCH_SETTINGS)
            rows = await session.execute(
                search_statement(len(book_ids)),
                {
                    "book_ids": list(book_ids),
                    "owner_id": owner_id,
                    "query": query,
                    "limit": limit,
                },
            )
            return _found(rows)

    async def _supports_iterative_scan(self) -> bool:
        if self._iterative_scan is None:
            async with self._sessions() as session:
                version = await session.scalar(
                    text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
                )
            if version is None:
                # Not created yet: do not cache, ask again on the next search, warn once.
                if not self._warned_missing:
                    self._warned_missing = True
                    log.warning("pgvector is not installed; searching without iterative scan")
                return False
            self._iterative_scan = supports_iterative_scan(version)
            if not self._iterative_scan:
                log.warning(
                    "pgvector %s is older than 0.8; per-book vector search may return too few rows",
                    version,
                )
        return self._iterative_scan


class QdrantChunkSearcher(SqlChunkSearcher):
    """Vector search in Qdrant (ADR 0020); texts, the owner check and keywords in Postgres."""

    def __init__(self, sessions: async_sessionmaker[AsyncSession], index: VectorIndex) -> None:
        super().__init__(sessions)
        self._index = index

    async def vector_search(
        self, book_ids: Sequence[UUID], embedding: Sequence[float], limit: int, *, owner_id: str
    ) -> list[RetrievedChunk]:
        ids = await self._index.search(book_ids, embedding, limit)
        stmt = (
            select(*_FOUND_COLUMNS)
            .join(Book, Book.id == Chunk.book_id)
            .where(Chunk.id.in_(ids), Chunk.book_id.in_(book_ids), Book.owner_id == owner_id)
        )
        async with self._sessions() as session:
            by_id = {c.id: c for c in _found(await session.execute(stmt))}
            # Qdrant's order is the ranking. It may still hold points of a chunk that is gone.
            found = [by_id[i] for i in ids if i in by_id]
            if not found and await session.scalar(
                select(
                    exists().where(
                        Chunk.book_id.in_(book_ids),
                        Chunk.embedding.is_not(None),
                        Book.id == Chunk.book_id,
                        Book.owner_id == owner_id,
                    )
                )
            ):
                # An empty list would become "not in the book".
                raise VectorIndexUnavailable("Qdrant holds no vector of these books")
        return found
