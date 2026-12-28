"""BM25 keyword search: the words of texts, and the search with pg_textsearch (ADR 0012).

Terms are the lexemes of the `simple` text search configuration plus adjacent-word pairs
(`chunks.tsv_bi`, #95: a stand-in for word segmentation that needs no dependency), so query and
chunks tokenise alike. Migration 0009 creates the index `ix_chunks_bm25` and the `bm25_*` functions.
Keyword search in Qdrant (ADR 0023, the default) takes the same words, without the marker word.
"""

from typing import Any

from sqlalchemy import ColumnElement, TextClause, func, text

from book_rag_api.models import Chunk

# Settings of the searching transaction (`true`: until it ends, so they also hold behind a pooler).
# - `text @@ tsquery` parses the text with `default_text_search_config`, and the index is used only
#   when that equals the index's own configuration.
# - The filter is applied inside the index only when its words are known at planning time. After
#   five runs of a prepared statement Postgres may switch to one plan made without them.
SEARCH_SETTINGS = text(
    "SELECT set_config('default_text_search_config', 'pg_catalog.simple', true),"
    " set_config('plan_cache_mode', 'force_custom_plan', true)"
)

_DOC = "bm25_doc(c.tsv_bi, c.book_id)"
_DISTANCE = f"{_DOC} <@> to_bm25query(bm25_words(:query), 'ix_chunks_bm25')"


# The books asked for that are this owner's (none of another owner's). Not a join to `books`: from a
# join the planner reads each book's chunks and scores them outside the ranking index, about 1 ms a
# chunk (0.8 s for 750 chunks; #461). An array built before the search leaves it no such plan, and
# IS TRUE keeps it off the book index for the same reason.
_OWNED = (
    "(c.book_id = ANY(ARRAY(SELECT b.id FROM books b"
    " WHERE b.id = ANY(:book_ids) AND b.owner_id = :owner_id))) IS TRUE"
)


def _sql(book_filter: str) -> str:
    # Distances are negative, smaller is better; 0 means that no query word matched.
    return f"""
SELECT r.id, r.book_id, r.text, r.page, r.section_path
FROM (
  SELECT c.id, c.book_id, c.text, c.page, c.section_path, {_DISTANCE} AS distance
  FROM chunks c
  WHERE {book_filter}
  ORDER BY {_DISTANCE}
  LIMIT :limit
) r
WHERE r.distance < 0
ORDER BY r.distance
"""


# Parameters of both: :query, :owner_id, :book_ids (uuid[]), :limit.
# One book: its marker word is filtered inside the index, so only its matching chunks are scored.
SEARCH_ONE_BOOK = text(
    _sql(f"{_DOC} @@ bm25_filter(:query, (CAST(:book_ids AS uuid[]))[1]) AND {_OWNED}")
)
# Several books: a plain filter after ranking, about twice as fast there (#423).
SEARCH_BOOKS = text(_sql(_OWNED))


def words_of_chunk() -> ColumnElement[Any]:
    """A column of `chunks`: its search words separated by spaces, as `bm25_doc` writes them but
    without the marker word of the book that they start with."""
    return func.substr(
        func.bm25_doc(Chunk.tsv_bi, Chunk.book_id),
        func.length(func.bm25_book(Chunk.book_id)) + 2,
    )


# The words of a question, separated by spaces; NULL when it has none.
QUERY_WORDS = text("SELECT bm25_words(:query)")


def search_statement(n_books: int) -> TextClause:
    """The statement for a search over `n_books` books."""
    return SEARCH_ONE_BOOK if n_books == 1 else SEARCH_BOOKS
