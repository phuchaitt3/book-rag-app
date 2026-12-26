"""keyword search on pg_textsearch: one BM25 index over all chunks (ADR 0012, #461)

Builds the index from the stored `chunks.tsv_bi`, so no book is uploaded again. A plain
`CREATE INDEX` blocks writes to `chunks` (uploads) while it builds, not reads. Then drops what only
the old search read: `book_terms`, `chunks.token_count`, `chunks.tsv` and the two GIN indexes.

Needs the image in `infra/db`: pg_textsearch must be in `shared_preload_libraries`.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-23 14:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The index holds one text per chunk, `bm25_doc`: a marker word for the chunk's book, then each
# `tsv_bi` lexeme once per position. The marker lets a one-book search filter inside the index;
# any other condition is applied after ranking. A pair 'hoc sinh' would split into two words, so
# 'qxq' joins it (letters only: the parser keeps one word).
#
# All four functions are IMMUTABLE so that the planner turns them into constants: the filter is
# applied inside the index only when its words are known at planning time. Names are qualified
# because an index build runs with an empty search_path.
FUNCTIONS = [
    # letters only, so the marker is one word for the parser
    """
CREATE FUNCTION bm25_book(b uuid) RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
  SELECT 'bk' || translate(b::text, '0123456789-', 'ghijklmnop')
$$""",
    """
CREATE FUNCTION bm25_doc(v tsvector, b uuid) RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
  SELECT public.bm25_book(b)
         || coalesce(' ' || string_agg(replace(u.lexeme, ' ', 'qxq'), ' '), '')
  FROM unnest(v) u, generate_series(1, cardinality(u.positions))
$$""",
    """
CREATE FUNCTION bm25_words(q text) RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
  SELECT string_agg(replace(lexeme, ' ', 'qxq'), ' ')
  FROM unnest(to_tsvector('simple', q) || public.bigram_tsvector(q))
$$""",
    # (the book) and (any single word of the query). A chunk with a pair of the query also holds
    # its two words, so pairs are left out. pg_textsearch filters at most 64 words inside the
    # index (over that, a search read the whole table), so 63 words are used besides the book,
    # longest first (a rough stand-in for rarest). All words still count in the score.
    r"""
CREATE FUNCTION bm25_filter(q text, book uuid) RETURNS tsquery
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
  SELECT public.bm25_book(book)::tsquery && string_agg(
           '''' || replace(replace(w, '\', '\\'), '''', '''''') || '''', ' | ')::tsquery
  FROM (SELECT w FROM unnest(tsvector_to_array(to_tsvector('simple', q))) w
        ORDER BY length(w) DESC, w LIMIT 63) t
$$""",
]


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_textsearch")
    for function in FUNCTIONS:
        op.execute(function)

    op.drop_table("book_terms")
    op.drop_index("ix_chunks_tsv_bi", table_name="chunks", postgresql_using="gin")
    op.drop_index("ix_chunks_tsv", table_name="chunks", postgresql_using="gin")
    op.drop_column("chunks", "token_count")
    op.drop_column("chunks", "tsv")

    op.execute(
        "CREATE INDEX ix_chunks_bm25 ON chunks USING bm25 (bm25_doc(tsv_bi, book_id)) "
        "WITH (text_config='simple', k1=1.2, b=0.75)"
    )
    # ANALYZE would keep long sample texts of the indexed expression, and the planner reads them
    # for the filter in every search (11 ms of planning; 0.4 ms without them).
    op.execute("ALTER INDEX ix_chunks_bm25 ALTER COLUMN 1 SET STATISTICS 0")


def downgrade() -> None:
    op.drop_index("ix_chunks_bm25", table_name="chunks")
    op.execute("DROP FUNCTION bm25_filter(text, uuid)")
    op.execute("DROP FUNCTION bm25_words(text)")
    op.execute("DROP FUNCTION bm25_doc(tsvector, uuid)")
    op.execute("DROP FUNCTION bm25_book(uuid)")
    op.execute("DROP EXTENSION IF EXISTS pg_textsearch")

    # The layout of 0008, filled again from the stored text (the statements of 0001, 0003, 0007).
    op.add_column(
        "chunks",
        sa.Column(
            "tsv",
            postgresql.TSVECTOR(),
            sa.Computed("to_tsvector('simple', text)", persisted=True),
        ),
    )
    op.create_index("ix_chunks_tsv", "chunks", ["tsv"], postgresql_using="gin")
    op.create_index("ix_chunks_tsv_bi", "chunks", ["tsv_bi"], postgresql_using="gin")
    op.add_column(
        "chunks", sa.Column("token_count", sa.Integer(), server_default="0", nullable=False)
    )
    op.create_table(
        "book_terms",
        sa.Column("book_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("term", sa.Text(), nullable=False),
        sa.Column("df", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["book_id"], ["books.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("book_id", "term"),
    )
    op.execute(
        "UPDATE chunks SET token_count = "
        "(SELECT coalesce(sum(cardinality(positions)), 0) FROM unnest(tsv_bi))"
    )
    op.execute(
        "INSERT INTO book_terms (book_id, term, df) "
        "SELECT c.book_id, u.lexeme, count(*) FROM chunks c, unnest(c.tsv_bi) u GROUP BY 1, 2"
    )
