"""Four designs for the BM25 keyword leg, compared in #423 (ADR 0012).

All four read the schema of migration 0008 (`books`, `chunks.tsv_bi`, `chunks.token_count`,
`book_terms`), the one before #461 moved the app to design 4, and
keep the book-owner check and the rare-word rule (`RARE_SHARE`) of today's query. The SQL of
designs 2 to 4 lives here; design 1 is the app's `BM25_SEARCH` of that time, frozen in
`old_search.py`. "Today" below and in the results means that search. The app's own design 4 is in
`book_rag_api/lexical.py` and migration 0009.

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

from old_search import BM25_SEARCH, K1, RARE_SHARE, B
from sqlalchemy import TextClause, text

__all__ = [
    "BIGRAM_JOIN",
    "BM25_INDEX",
    "BM25_SEARCH",
    "FIXED_SEARCH",
    "K1",
    "PGTS_DDL",
    "PGTS_SEARCH_MANY",
    "PGTS_SEARCH_ONE",
    "PGTS_SETTINGS",
    "POSTINGS_BUILD",
    "POSTINGS_DDL",
    "RARE_SHARE",
    "WORDLIST_SEARCH",
    "B",
    "pgts_search",
    "pgts_token",
    "pgts_tokens",
    "pgts_union",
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
# The index holds one text per chunk, `bm25_doc`: a marker word for the chunk's book, then each
# `tsv_bi` lexeme once per position, so word counts match `tsv_bi`. A bigram lexeme 'hoc sinh' would
# split into two words, so BIGRAM_JOIN joins them (letters only: the parser keeps one word).
#
# Why the book is a word in the index: pg_textsearch applies any other condition after ranking. At
# 200,000 chunks one 375-chunk book is 0.2% of the table, and both plans were far over the 20 ms
# limit (#423, local check): scoring every chunk of the book, or reading the ranking and dropping
# about 9,700 chunks of other books. A `@@` filter on the indexed text is applied inside the ranked
# scan, so only the book's matching chunks are scored. Several books use the plain filter instead
# (`pgts_search`): they are a larger share of the table, and it was about twice as fast there.
BIGRAM_JOIN = "qxq"
BM25_INDEX = "ix_chunks_bm25"
FILTER_WORDS = 63  # with the book, the 64 words pg_textsearch filters inside the index


def pgts_token(lexeme: str) -> str:
    """The single token that stands for one `tsv_bi` lexeme in the pg_textsearch index."""
    return lexeme.replace(" ", BIGRAM_JOIN)


def pgts_tokens(lexemes: dict[str, int]) -> list[str]:
    """Index tokens of a chunk given its lexemes and word counts, without the book marker."""
    return sorted(pgts_token(w) for w, n in lexemes.items() for _ in range(n))


# The four functions are IMMUTABLE so that the planner turns them into constants: the filter is
# applied inside the index only when its words are known at planning time. Names are qualified
# because an index build runs with an empty search_path.
PGTS_DDL = [
    "CREATE EXTENSION IF NOT EXISTS pg_textsearch",
    # letters only, so the marker is one word for the parser
    """
CREATE FUNCTION bm25_book(b uuid) RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
  SELECT 'bk' || translate(b::text, '0123456789-', 'ghijklmnop')
$$""",
    f"""
CREATE FUNCTION bm25_doc(v tsvector, b uuid) RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
  SELECT public.bm25_book(b)
         || coalesce(' ' || string_agg(replace(u.lexeme, ' ', '{BIGRAM_JOIN}'), ' '), '')
  FROM unnest(v) u, generate_series(1, cardinality(u.positions))
$$""",
    f"""
CREATE FUNCTION bm25_words(q text) RETURNS text
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
  SELECT string_agg(replace(lexeme, ' ', '{BIGRAM_JOIN}'), ' ')
  FROM unnest(to_tsvector('simple', q) || public.bigram_tsvector(q))
$$""",
    # (the book) and (any single word of the query). A chunk with a bigram of the query also holds
    # its two words, so bigrams are left out. A filter of over 64 words is not applied inside the
    # index: the query then read the whole table (113 s at 200,000 chunks).
    # So at most FILTER_WORDS are used, longest first (a rough stand-in for rarest); all words still
    # count in the score.
    r"""
CREATE FUNCTION bm25_filter(q text, book uuid) RETURNS tsquery
LANGUAGE sql IMMUTABLE PARALLEL SAFE AS $$
  SELECT public.bm25_book(book)::tsquery && string_agg(
           '''' || replace(replace(w, '\', '\\'), '''', '''''') || '''', ' | ')::tsquery
  FROM (SELECT w FROM unnest(tsvector_to_array(to_tsvector('simple', q))) w
        ORDER BY length(w) DESC, w LIMIT """
    + f"""{FILTER_WORDS}) t
$$""",
    f"CREATE INDEX {BM25_INDEX} ON chunks USING bm25 (bm25_doc(tsv_bi, book_id)) "
    f"WITH (text_config='simple', k1={K1}, b={B})",
    # ANALYZE would keep long sample texts of the indexed expression, and the planner reads them for
    # the `@@` filter in every search (11 ms of planning; 0.4 ms without them).
    f"ALTER INDEX {BM25_INDEX} ALTER COLUMN 1 SET STATISTICS 0",
]

# `text @@ tsquery` reads the text with this setting, and the index is used only when it equals the
# index's text_config: every connection that searches needs it.
PGTS_SETTINGS = {"default_text_search_config": "pg_catalog.simple"}

# Parameters: :query, :owner_id, :book_ids (uuid[]), :limit. One list over all selected books.
# Scores are negative (smaller is better); the column is `score`, where larger is better, to match
# the others. A distance of 0 means no query word matched: designs 1 to 3 never return such a chunk.
_DOC = "bm25_doc(c.tsv_bi, c.book_id)"
_DISTANCE = f"{_DOC} <@> to_bm25query(bm25_words(:query), '{BM25_INDEX}')"


def _pgts_sql(book_filter: str) -> str:
    return f"""
SELECT r.id, r.book_id, r.text, r.page, r.section_path, -r.distance AS score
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


PGTS_SEARCH_ONE = text(_pgts_sql(f"{_DOC} @@ bm25_filter(:query, (CAST(:book_ids AS uuid[]))[1])"))
# IS TRUE keeps the planner off the book index, which would score every chunk of the books.
PGTS_SEARCH_MANY = text(_pgts_sql("(c.book_id = ANY(:book_ids)) IS TRUE"))


def pgts_search(n_books: int) -> TextClause:
    """Design 4's statement for a search over `n_books` books."""
    return PGTS_SEARCH_ONE if n_books == 1 else PGTS_SEARCH_MANY


def pgts_union(n_books: int) -> TextClause:
    """One one-book search per book, merged by score, in one statement (#423, ten-book growth).

    Same parameters and ranking as `PGTS_SEARCH_MANY`: scores use whole-index statistics, so the
    lists of different books are comparable. The branches are written out, not joined to a list of
    books, because the filter is applied inside the index only when its words are known at planning
    time.
    """
    branches = "\n  UNION ALL\n".join(
        f"""  (SELECT c.id, c.book_id, c.text, c.page, c.section_path, {_DISTANCE} AS distance
   FROM chunks c
   WHERE {_DOC} @@ bm25_filter(:query, (CAST(:book_ids AS uuid[]))[{i}])
     AND EXISTS (SELECT 1 FROM books b WHERE b.id = c.book_id AND b.owner_id = :owner_id)
   ORDER BY {_DISTANCE}
   LIMIT :limit)"""
        for i in range(1, n_books + 1)
    )
    return text(f"""
SELECT r.id, r.book_id, r.text, r.page, r.section_path, -r.distance AS score
FROM (
{branches}
) r
WHERE r.distance < 0
ORDER BY r.distance
LIMIT :limit
""")
