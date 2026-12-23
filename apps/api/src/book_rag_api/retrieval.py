import logging
import re
from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import Select, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from book_rag.retrieval import RetrievedChunk
from book_rag_api.lexical import SEARCH_SETTINGS, search_statement
from book_rag_api.models import Book, Chunk

log = logging.getLogger(__name__)

_WORD = re.compile(r"\w+")

# pgvector 0.8 added iterative index scans; the setting does not exist before that.
_ITERATIVE_SCAN_MIN_VERSION = (0, 8)


def supports_iterative_scan(version: str | None) -> bool:
    """Whether an `extversion` of pgvector (for example `0.8.0`, `0.8.0-dev`) is 0.8 or newer."""
    parts = tuple(int(p) for p in re.findall(r"\d+", version or "")[:2])
    return parts >= _ITERATIVE_SCAN_MIN_VERSION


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
            select(Chunk)
            .join(Book, Book.id == Chunk.book_id)
            .where(
                Chunk.book_id.in_(book_ids),
                Book.owner_id == owner_id,
                Chunk.embedding.is_not(None),
            )
            .order_by(Chunk.embedding.cosine_distance(list(embedding)))
            .limit(limit)
        )
        setup: list[str] = []
        if await self._supports_iterative_scan():
            # With a `book_id` filter the HNSW index alone can return few or no rows,
            # because it keeps only about `hnsw.ef_search` candidates before the filter.
            # The walk is bounded by `hnsw.max_scan_tuples` (20,000 by default), so it
            # covers today's corpus, not millions of chunks (see ADR 0002).
            setup.append("SET LOCAL hnsw.iterative_scan = strict_order")
        return await self._fetch(stmt, setup)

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
            return [
                RetrievedChunk(
                    id=r.id,
                    text=r.text,
                    page=r.page,
                    section_path=r.section_path,
                    book_id=r.book_id,
                )
                for r in rows
            ]

    async def _fetch(self, stmt: Select[Chunk], setup: Sequence[str] = ()) -> list[RetrievedChunk]:
        async with self._sessions() as session:
            for statement in setup:
                # `LOCAL` lasts for this transaction, so it also holds behind a pooler.
                await session.execute(text(statement))
            rows = await session.scalars(stmt)
            return [
                RetrievedChunk(
                    id=c.id,
                    text=c.text,
                    page=c.page,
                    section_path=c.section_path,
                    book_id=c.book_id,
                )
                for c in rows
            ]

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
