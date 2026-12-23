"""The keyword search that #461 replaced, frozen for the experiments that compare against it.

Copied from `book_rag_api` as of commit 4e8ef2c (ADR 0011): BM25 from statistics stored per book.
It reads columns and a table that migration 0009 removes, so a database for it is migrated to
`SCHEMA`, not to `head`. Do not change the SQL: published results rest on it.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

SCHEMA = "0008"  # the last migration that still has `book_terms`, `token_count` and `tsv`

# BM25 parameters (the usual defaults) and the share of a book's chunks above which a query
# word is too common to select candidates with; it still counts in the score.
K1 = 1.2
B = 0.75
RARE_SHARE = 0.2

_WORD = re.compile(r"\w+")


def or_query(query: str) -> str:
    """A `to_tsquery` string matching any word of `query`; empty if it has no words."""
    return " | ".join(_WORD.findall(query))


REFRESH = (
    "UPDATE chunks SET token_count = "
    "(SELECT coalesce(sum(cardinality(positions)), 0) FROM unnest(tsv_bi)) "
    "WHERE book_id = :book_id",
    "DELETE FROM book_terms WHERE book_id = :book_id",
    "INSERT INTO book_terms (book_id, term, df) "
    "SELECT c.book_id, u.lexeme, count(*) FROM chunks c, unnest(c.tsv_bi) u "
    "WHERE c.book_id = :book_id GROUP BY 1, 2",
)

# `k1` and `b` are cast to float8: asyncpg types a bare `:k1` as an integer (from `:k1 + 1`) and
# truncates 1.2 to 1 and 0.75 to 0, which switches length normalisation off (#430).
# Both `s` and `cands` check that the book belongs to :owner_id, so another owner's book gives
# no rows. Candidates are the chunks the GIN index finds for the query's rare words (all words
# when none is rare); each is scored over every query word that the book contains. A term is
# quoted and cast to `tsquery`, which takes a quoted lexeme as it is (a pair 'hoc sinh' stays one
# lexeme, and punctuation inside a lexeme cannot be read as syntax).
BM25_SEARCH = text(
    r"""
WITH q AS (
  SELECT lexeme AS term, cardinality(positions) AS qtf
  FROM unnest(to_tsvector('simple', :query) || bigram_tsvector(:query))
), s AS (
  SELECT count(*)::float AS n, nullif(avg(token_count), 0)::float AS avgdl
  FROM chunks WHERE book_id = :book_id
    AND EXISTS (SELECT 1 FROM books WHERE id = :book_id AND owner_id = :owner_id)
), qt AS (
  SELECT q.term, q.qtf, t.df::float AS df,
         '''' || replace(replace(q.term, '\', '\\'), '''', '''''') || '''' AS quoted
  FROM q JOIN book_terms t ON t.term = q.term AND t.book_id = :book_id
), cands AS (
  SELECT c.id, c.text, c.page, c.section_path, c.tsv_bi, c.token_count
  FROM chunks c
  WHERE c.book_id = :book_id
    AND EXISTS (SELECT 1 FROM books b WHERE b.id = c.book_id AND b.owner_id = :owner_id)
    AND c.tsv_bi @@ CAST(coalesce(
      (SELECT string_agg(quoted, ' | ') FROM qt WHERE df <= :share * (SELECT n FROM s)),
      (SELECT string_agg(quoted, ' | ') FROM qt)) AS tsquery)
)
SELECT d.id, d.text, d.page, d.section_path
FROM cands d, unnest(d.tsv_bi) u JOIN qt ON qt.term = u.lexeme, s
GROUP BY d.id, d.text, d.page, d.section_path, d.token_count, s.avgdl, s.n
ORDER BY sum(qt.qtf * ln(1 + (s.n - qt.df + 0.5) / (qt.df + 0.5))
             * cardinality(u.positions) * (CAST(:k1 AS float8) + 1)
             / (cardinality(u.positions)
                + CAST(:k1 AS float8) * (1 - CAST(:b AS float8)
                  + CAST(:b AS float8) * d.token_count / coalesce(s.avgdl, 1)))) DESC
LIMIT :limit
"""
)


# The search before ADR 0011. The app kept it for a book that had no stored statistics.
TS_RANK_SEARCH = text(
    """
SELECT c.id, c.text, c.page, c.section_path
FROM chunks c JOIN books b ON b.id = c.book_id
WHERE c.book_id = :book_id AND b.owner_id = :owner_id
  AND c.tsv @@ to_tsquery('simple', :tsquery)
ORDER BY ts_rank_cd(c.tsv, to_tsquery('simple', :tsquery)) DESC
LIMIT :limit
"""
)


async def refresh_book_stats(session: AsyncSession, book_id: UUID) -> None:
    """Recompute chunk lengths and term document frequencies for one book."""
    for statement in REFRESH:
        await session.execute(text(statement), {"book_id": book_id})


class OldSearcher:
    """The old `SqlChunkSearcher.text_search`: each book ranked alone, lists interleaved by rank."""

    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions

    async def text_search(
        self, book_ids: Sequence[UUID], query: str, limit: int, *, owner_id: str
    ) -> list[tuple[UUID, UUID]]:
        """(chunk ID, book ID) of the best chunks, best first."""
        if not or_query(query):
            return []
        per_book = [await self._one_book(b, query, limit, owner_id) for b in book_ids]
        merged = [
            (found[rank], book)
            for rank in range(limit)
            for book, found in zip(book_ids, per_book, strict=True)
            if rank < len(found)
        ]
        return merged[:limit]

    async def _one_book(self, book_id: UUID, query: str, limit: int, owner_id: str) -> list[UUID]:
        params: dict[str, Any] = {
            "book_id": book_id, "owner_id": owner_id, "query": query, "share": RARE_SHARE,
            "k1": K1, "b": B, "limit": limit,
        }  # fmt: skip
        async with self._sessions() as session:
            # The app asked this before every search, so its cost belongs in a timing.
            await session.scalar(
                text(
                    "SELECT EXISTS (SELECT 1 FROM book_terms t JOIN books b ON b.id = t.book_id"
                    " WHERE t.book_id = :book_id AND b.owner_id = :owner_id)"
                ),
                {"book_id": book_id, "owner_id": owner_id},
            )
            return [r.id for r in await session.execute(BM25_SEARCH, params)]

    async def ts_rank_search(
        self, book_id: UUID, query: str, limit: int, *, owner_id: str
    ) -> list[UUID]:
        params = {
            "book_id": book_id, "owner_id": owner_id, "tsquery": or_query(query), "limit": limit,
        }  # fmt: skip
        async with self._sessions() as session:
            return [r.id for r in await session.execute(TS_RANK_SEARCH, params)]
