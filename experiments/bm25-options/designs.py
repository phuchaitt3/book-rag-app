"""Four designs for the BM25 keyword leg, compared in #423 (ADR 0012).

All four read the app's schema (`books`, `chunks.tsv_bi`, `chunks.token_count`, `book_terms`) and
keep the book-owner check and the rare-word rule (`RARE_SHARE`) of today's query. The SQL of
designs 2 to 4 lives here, not in `apps/`; design 1 is the app's own `BM25_SEARCH`, so the baseline
cannot drift from what ships.

| # | name       | extra tables                    | scores equal today's? |
|---|------------|---------------------------------|-----------------------|
| 1 | today      | none                            | (baseline)            |
| 2 | fixed      | none                            | yes, same formula     |
| 3 | word list  | `bm25_postings`                 | yes, same formula     |
| 4 | pg_textsearch | extension index `ix_chunks_bm25` | no: statistics span the whole index |

Designs 1 and 2 rank one book per statement (the app merges the per-book lists by rank). Design 3
ranks any number of books in one statement and returns `rn`, the rank inside each book. Design 4
ranks all selected books together, because its scores are comparable across books.
"""

from __future__ import annotations

from sqlalchemy import text

from book_rag_api.lexical import BM25_SEARCH, K1, RARE_SHARE, B

__all__ = [
    "BIGRAM_JOIN",
    "BM25_INDEX",
    "BM25_SEARCH",
    "FIXED_SEARCH",
    "K1",
    "PGTS_DDL",
    "PGTS_SEARCH",
    "POSTINGS_BUILD",
    "POSTINGS_DDL",
    "RARE_SHARE",
    "WORDLIST_SEARCH",
    "B",
    "pgts_token",
    "pgts_tokens",
]

# The query's words as (term, query term frequency): unigrams and syllable bigrams, the same
# lexemes as `chunks.tsv_bi` (#95), so a query and a chunk tokenise alike.
_Q = r"""
q AS (
  SELECT lexeme AS term, cardinality(positions) AS qtf
  FROM unnest(to_tsvector('simple', :query) || bigram_tsvector(:query))
)"""

# ------------------------------------------------------------------ design 2: fixed query
# Same tables and formula as today's query (which casts `k1` and `b` to float8 since #430;
# before that, asyncpg truncated them to 1 and 0). The difference: `unpacked` unpacks each
# candidate's
# word list once (MATERIALIZED stops the planner from repeating it for every query word, which
# was 456 unpackings for 38 candidates and 12 words, diag-20000-as_is.txt). The word's score
# terms are then joined to the query words. Columns: id, text, page, section_path, score.
FIXED_SEARCH = text(
    r"""
WITH """
    + _Q
    + r""", s AS (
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
), unpacked AS MATERIALIZED (
  SELECT d.id, u.lexeme, cardinality(u.positions) AS tf
  FROM cands d, unnest(d.tsv_bi) u
), scored AS (
  SELECT p.id,
         sum(qt.qtf * ln(1 + (s.n - qt.df + 0.5) / (qt.df + 0.5))
             * p.tf * (CAST(:k1 AS float8) + 1)
             / (p.tf + CAST(:k1 AS float8) * (1 - CAST(:b AS float8)
                 + CAST(:b AS float8) * c.token_count / coalesce(s.avgdl, 1)))) AS score
  FROM unpacked p JOIN qt ON qt.term = p.lexeme JOIN cands c ON c.id = p.id, s
  GROUP BY p.id
)
SELECT d.id, d.text, d.page, d.section_path, sc.score
FROM scored sc JOIN cands d ON d.id = sc.id
ORDER BY sc.score DESC
LIMIT :limit
"""
)

# ------------------------------------------------------------------ design 3: word list
# One row per (book, word): the word's document frequency and three packed arrays, aligned by
# position and sorted by chunk id: the chunks that hold the word, the word's count in each, and
# each chunk's length (`token_count`). One row per word per chunk was rejected (about 250M rows
# at 1M chunks, ADR 0012). A search reads at most one row per (book, query word).
POSTINGS_DDL = """
CREATE TABLE bm25_postings (
  book_id uuid NOT NULL REFERENCES books (id) ON DELETE CASCADE,
  term text NOT NULL,
  df integer NOT NULL,
  chunk_ids uuid[] NOT NULL,
  tfs integer[] NOT NULL,
  dls integer[] NOT NULL,
  PRIMARY KEY (book_id, term)
)"""

# Build for every book, or for one book with `WHERE c.book_id = :book_id` (the cost of adding a
# book, criterion 7). Needs `chunks.token_count` filled first, as `refresh_book_stats` does.
POSTINGS_BUILD = """
INSERT INTO bm25_postings (book_id, term, df, chunk_ids, tfs, dls)
SELECT c.book_id, u.lexeme, count(*), array_agg(c.id ORDER BY c.id),
       array_agg(cardinality(u.positions) ORDER BY c.id),
       array_agg(c.token_count ORDER BY c.id)
FROM chunks c, unnest(c.tsv_bi) u
{where}
GROUP BY c.book_id, u.lexeme"""

# Parameters: :query, :owner_id, :book_ids (uuid[]), :share, :k1, :b, :limit. Another owner's
# book is dropped in `s`, and `qt` joins to `s`, so it gives no rows. Candidates are the chunks in
# the postings of a book's rare words (all its words when none is rare), as in today's query; each
# candidate is scored over every query word its book holds. Columns: book_id, rn (rank inside the
# book), id, text, page, section_path, score.
WORDLIST_SEARCH = text(
    r"""
WITH """
    + _Q
    + r""", s AS (
  SELECT c.book_id, count(*)::float AS n, nullif(avg(c.token_count), 0)::float AS avgdl
  FROM chunks c JOIN books b ON b.id = c.book_id
  WHERE b.id = ANY(:book_ids) AND b.owner_id = :owner_id
  GROUP BY c.book_id
), qt AS (
  SELECT p.book_id, q.qtf, p.df::float AS df, p.chunk_ids, p.tfs, p.dls, s.n, s.avgdl,
         p.df <= :share * s.n AS rare
  FROM q JOIN bm25_postings p ON p.term = q.term
  JOIN s ON s.book_id = p.book_id
  WHERE p.book_id = ANY(:book_ids)
), pick AS (
  SELECT *, rare OR NOT bool_or(rare) OVER (PARTITION BY book_id) AS selects
  FROM qt
), cand AS (
  SELECT DISTINCT pick.book_id, x.id
  FROM pick, unnest(pick.chunk_ids) AS x(id)
  WHERE pick.selects
), scored AS (
  SELECT qt.book_id, x.id,
         sum(qt.qtf * ln(1 + (qt.n - qt.df + 0.5) / (qt.df + 0.5))
             * x.tf * (CAST(:k1 AS float8) + 1)
             / (x.tf + CAST(:k1 AS float8) * (1 - CAST(:b AS float8)
                 + CAST(:b AS float8) * x.dl / coalesce(qt.avgdl, 1)))) AS score
  FROM qt CROSS JOIN LATERAL unnest(qt.chunk_ids, qt.tfs, qt.dls) AS x(id, tf, dl)
  JOIN cand ON cand.book_id = qt.book_id AND cand.id = x.id
  GROUP BY qt.book_id, x.id
), ranked AS (
  SELECT book_id, id, score,
         row_number() OVER (PARTITION BY book_id ORDER BY score DESC) AS rn
  FROM scored
)
SELECT r.book_id, r.rn, r.id, c.text, c.page, c.section_path, r.score
FROM ranked r JOIN chunks c ON c.id = r.id
WHERE r.rn <= :limit
ORDER BY r.book_id, r.rn
"""
)

# ------------------------------------------------------------------ design 4: pg_textsearch
# pg_textsearch (Timescale) indexes text or text[] and flattens an array by joining its elements
# with spaces, so a bigram lexeme 'hoc sinh' would split into two words. `pgts_token` joins the
# two words with BIGRAM_JOIN instead (letters only, so the default parser keeps one word), and
# `bm25_tokens` repeats each lexeme once per position so word counts match `tsv_bi`.
BIGRAM_JOIN = "qxq"
BM25_INDEX = "ix_chunks_bm25"


def pgts_token(lexeme: str) -> str:
    """The single token that stands for one `tsv_bi` lexeme in the pg_textsearch index."""
    return lexeme.replace(" ", BIGRAM_JOIN)


def pgts_tokens(lexemes: dict[str, int]) -> list[str]:
    """Index tokens of a chunk given its lexemes and word counts (the SQL function's result)."""
    return sorted(pgts_token(w) for w, n in lexemes.items() for _ in range(n))


PGTS_DDL = [
    "CREATE EXTENSION IF NOT EXISTS pg_textsearch",
    f"""
CREATE FUNCTION bm25_tokens(v tsvector) RETURNS text[]
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
  SELECT coalesce(array_agg(replace(u.lexeme, ' ', '{BIGRAM_JOIN}')), '{{}}')
  FROM unnest(v) u, generate_series(1, cardinality(u.positions))
$$""",
    f"CREATE INDEX {BM25_INDEX} ON chunks USING bm25 (bm25_tokens(tsv_bi)) "
    f"WITH (text_config='simple', k1={K1}, b={B})",
]

# Parameters: :query, :owner_id, :book_ids (uuid[]), :limit. One list over all selected books;
# the book filter is a condition applied while the index is read in score order. Scores are
# negative (smaller is better); the column is `score`, where larger is better, to match the others.
# The words are a scalar subquery, not a column of a joined table: the index can only be read in
# score order when the right side of `<@>` is fixed for the whole statement. With a joined column
# every chunk of the selected books was scored one by one (about 0.33 ms each, #423 trial run).
_WORDS = f"""(SELECT string_agg(replace(lexeme, ' ', '{BIGRAM_JOIN}'), ' ')
    FROM unnest(to_tsvector('simple', :query) || bigram_tsvector(:query)))"""
_DISTANCE = f"bm25_tokens(c.tsv_bi) <@> to_bm25query({_WORDS}, '{BM25_INDEX}')"
PGTS_SEARCH = text(
    f"""
SELECT r.id, r.book_id, r.text, r.page, r.section_path, -r.distance AS score
FROM (
  SELECT c.id, c.book_id, c.text, c.page, c.section_path, {_DISTANCE} AS distance
  FROM chunks c
  WHERE c.book_id = ANY(:book_ids)
    AND EXISTS (SELECT 1 FROM books b WHERE b.id = c.book_id AND b.owner_id = :owner_id)
  ORDER BY {_DISTANCE}
  LIMIT :limit
) r
ORDER BY r.distance
"""
)
