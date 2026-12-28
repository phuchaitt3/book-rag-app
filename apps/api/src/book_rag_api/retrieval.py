import re
from collections.abc import Iterable, Sequence
from typing import Any
from uuid import UUID

from sqlalchemy import Row, exists, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from book_rag.retrieval import RetrievedChunk
from book_rag_api.lexical import QUERY_WORDS, SEARCH_SETTINGS, search_statement
from book_rag_api.models import Book, Chunk
from book_rag_api.vector_index import VectorIndex, VectorIndexUnavailable

_WORD = re.compile(r"\w+")

# What an answer is built from. A whole `Chunk` would also load its vector of 1,024 numbers, which
# nothing reads and which was over half of the app's work per search (#506).
_FOUND_COLUMNS = (Chunk.id, Chunk.text, Chunk.page, Chunk.section_path, Chunk.book_id)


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

    async def vector_search(
        self, book_ids: Sequence[UUID], embedding: Sequence[float], limit: int, *, owner_id: str
    ) -> list[RetrievedChunk]:
        """Compares every chunk of the chosen books: there is no vector index (ADR 0020)."""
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
        async with self._sessions() as session:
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


class QdrantChunkSearcher(SqlChunkSearcher):
    """Vector search in Qdrant (ADR 0020); texts and the owner check in Postgres. Keyword search
    in Postgres, or in Qdrant when the index holds the words (ADR 0022)."""

    def __init__(self, sessions: async_sessionmaker[AsyncSession], index: VectorIndex) -> None:
        super().__init__(sessions)
        self._index = index

    async def vector_search(
        self, book_ids: Sequence[UUID], embedding: Sequence[float], limit: int, *, owner_id: str
    ) -> list[RetrievedChunk]:
        ids = await self._index.search(book_ids, embedding, limit)
        async with self._sessions() as session:
            found = await self._load(session, ids, book_ids, owner_id)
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

    async def text_search(
        self, book_ids: Sequence[UUID], query: str, limit: int, *, owner_id: str
    ) -> list[RetrievedChunk]:
        if not self._index.keywords:
            return await super().text_search(book_ids, query, limit, owner_id=owner_id)
        if not _WORD.search(query):
            return []
        async with self._sessions() as session:
            words = await session.scalar(QUERY_WORDS, {"query": query})
        if not words:
            return []
        # No match is a normal answer here; a lost collection is caught by the vector search.
        ids = await self._index.keyword_search(book_ids, words, limit)
        async with self._sessions() as session:
            return await self._load(session, ids, book_ids, owner_id)

    async def _load(
        self, session: AsyncSession, ids: Sequence[UUID], book_ids: Sequence[UUID], owner_id: str
    ) -> list[RetrievedChunk]:
        """These chunks in this order, without those of another owner or gone meanwhile."""
        stmt = (
            select(*_FOUND_COLUMNS)
            .join(Book, Book.id == Chunk.book_id)
            .where(Chunk.id.in_(ids), Chunk.book_id.in_(book_ids), Book.owner_id == owner_id)
        )
        by_id = {c.id: c for c in _found(await session.execute(stmt))}
        # Qdrant's order is the ranking. It may still hold points of a chunk that is gone.
        return [by_id[i] for i in ids if i in by_id]
