"""keyword search leaves Postgres: no index, no stored words (ADR 0023, #625)

Keyword search runs in Qdrant only. This drops the index `ix_chunks_bm25`, the stored word list
`chunks.tsv_bi` and what only they used. The words are made from `chunks.text` when a chunk is
copied to Qdrant (`bm25_chunk_words`), by the same rules as before, so the points that are there
stay valid. Dropping a generated column does not rewrite the table: the space of old rows is freed
as they are updated, or by `VACUUM FULL`.

`bigram_tsvector` now leaves out a pair that is too long for a tsvector instead of failing (#505).

The extension's package stays in the image of `infra/db`: 0009 still creates it on an empty
database, and dropping the index of an existing one needs its library.

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-29 12:00:00.000000
"""

import importlib.util
from collections.abc import Sequence
from pathlib import Path

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# As in 0007, with the limit of a tsvector's word (2,046 bytes).
BIGRAM_FUNCTION = r"""
CREATE OR REPLACE FUNCTION bigram_tsvector(t text) RETURNS tsvector
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
  SELECT coalesce(string_agg('''' || b || ''':' || p, ' ' ORDER BY b), '')::tsvector
  FROM (
    SELECT a.w || ' ' || c.w AS b,
           string_agg(least(a.n, 16383)::text, ',' ORDER BY a.n) AS p
    FROM (SELECT lower(m[1]) AS w, n FROM regexp_matches(t, '(\w+)', 'g')
          WITH ORDINALITY AS r(m, n)) a
    JOIN (SELECT lower(m[1]) AS w, n FROM regexp_matches(t, '(\w+)', 'g')
          WITH ORDINALITY AS r(m, n)) c ON c.n = a.n + 1
    WHERE octet_length(a.w) + 1 + octet_length(c.w) <= 2046
    GROUP BY 1
  ) g
$$
"""

# Each word once per place where it stands, so that Qdrant counts it as often. `bm25_words` (0009)
# makes the words of a question by the same rules, each once.
CHUNK_WORDS_FUNCTION = """
CREATE FUNCTION bm25_chunk_words(t text) RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
  SELECT coalesce(string_agg(replace(u.lexeme, ' ', 'qxq'), ' '), '')
  FROM unnest(to_tsvector('simple', t) || public.bigram_tsvector(t)) u,
       generate_series(1, cardinality(u.positions))
$$
"""


def upgrade() -> None:
    op.drop_index("ix_chunks_bm25", table_name="chunks")
    op.drop_column("chunks", "tsv_bi")
    op.execute("DROP FUNCTION bm25_filter(text, uuid)")
    op.execute("DROP FUNCTION bm25_doc(tsvector, uuid)")
    op.execute("DROP FUNCTION bm25_book(uuid)")
    op.execute("DROP EXTENSION IF EXISTS pg_textsearch")
    op.execute(BIGRAM_FUNCTION)
    op.execute(CHUNK_WORDS_FUNCTION)


def _functions_of_0009() -> list[str]:
    path = Path(__file__).with_name("0009_pg_textsearch.py")
    spec = importlib.util.spec_from_file_location("migration_0009", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    functions: list[str] = module.FUNCTIONS
    return functions


def downgrade() -> None:
    # Works out the words of every chunk and builds the index again; blocks uploads meanwhile.
    # `bigram_tsvector` keeps its limit: it gives the same pairs wherever the old one gave any.
    op.execute("DROP FUNCTION bm25_chunk_words(text)")
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_textsearch")
    for function in _functions_of_0009():
        if "bm25_words(" not in function:  # that one never left
            op.execute(function)
    op.add_column(
        "chunks",
        sa.Column(
            "tsv_bi",
            postgresql.TSVECTOR(),
            sa.Computed("to_tsvector('simple', text) || bigram_tsvector(text)", persisted=True),
        ),
    )
    op.execute(
        "CREATE INDEX ix_chunks_bm25 ON chunks USING bm25 (bm25_doc(tsv_bi, book_id)) "
        "WITH (text_config='simple', k1=1.2, b=0.75)"
    )
    op.execute("ALTER INDEX ix_chunks_bm25 ALTER COLUMN 1 SET STATISTICS 0")
