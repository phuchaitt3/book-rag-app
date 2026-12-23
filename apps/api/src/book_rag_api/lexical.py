"""BM25 keyword search with pg_textsearch: one index over all chunks (ADR 0012).

Terms are the lexemes of the `simple` text search configuration plus adjacent-word pairs
(`chunks.tsv_bi`, #95: a stand-in for word segmentation that needs no dependency), so query and
chunks tokenise alike. Migration 0009 creates the index `ix_chunks_bm25` and the `bm25_*` functions.
"""

from sqlalchemy import TextClause, text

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


def _sql(book_filter: str) -> str:
    # Distances are negative, smaller is better; 0 means that no query word matched. The owner
    # check gives no rows for another owner's book.
    return f"""
SELECT r.id, r.book_id, r.text, r.page, r.section_path
FROM (
  SELECT c.id, c.book_id, c.text, c.page, c.section_path, {_DISTANCE} AS distance
  FROM chunks c
  WHERE {book_filter}
    AND EXISTS (SELECT 1 FROM books b WHERE b.id = c.book_id AND b.owner_id = :owner_id)
  ORDER BY {_DISTANCE}
  LIMIT :limit
) r
WHERE r.distance < 0
ORDER BY r.distance
"""


# Parameters of both: :query, :owner_id, :book_ids (uuid[]), :limit.
# One book: its marker word is filtered inside the index, so only its matching chunks are scored.
SEARCH_ONE_BOOK = text(_sql(f"{_DOC} @@ bm25_filter(:query, (CAST(:book_ids AS uuid[]))[1])"))
# Several books: a plain filter after ranking, about twice as fast there (#423). IS TRUE keeps the
# planner off the book index, which would score every chunk of the books.
SEARCH_BOOKS = text(_sql("(c.book_id = ANY(:book_ids)) IS TRUE"))


def search_statement(n_books: int) -> TextClause:
    """The statement for a search over `n_books` books."""
    return SEARCH_ONE_BOOK if n_books == 1 else SEARCH_BOOKS
