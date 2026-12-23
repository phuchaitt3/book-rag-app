"""Tests of the four BM25 designs (#423, experiments/bm25-options/designs.py).

They run on a throw-away Postgres from Timescale's image (testcontainers; it holds pgvector and
pg_textsearch), and skip when Docker is not running. `BM25_TEST_IMAGE` names another image.
Run from the repository root:

    uv run pytest experiments/bm25-options/test_designs.py

The CI test job does not collect this folder (`testpaths` in the root pyproject.toml). The tests
that need the pg_textsearch extension skip when it is not in the image.
"""

from __future__ import annotations

import asyncio
import math
import os
import random
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).parent))

import designs  # noqa: E402

from book_rag_api.lexical import _REFRESH  # noqa: E402
from book_rag_api.models import EMBEDDING_DIM  # noqa: E402

OWNER = "dev-user"
STRANGER = "someone-else"
LIMIT = 10
# Words with a share above RARE_SHARE (0.2) come first; the tail is rare.
VOCAB = [
    "sách", "học", "sinh", "trang", "đọc", "cuốn", "chương", "người", "nước", "thủ", "đô",
    "hà", "nội", "việt", "nam", "mùa", "thu", "sông", "núi", "biển", "gió", "mưa", "lá", "hoa",
]  # fmt: skip
SPECIAL = {
    0: "Ông O'Brien đọc sách ở c:\\temp\\file và nói 'xin chào' với người học sinh",
    1: "quark zebra học sinh sách hiếm",
    2: "a b a b a b",
}
QUERIES = [
    "sách",  # one common word
    "học sinh",  # two common words, and their bigram
    "zebra",  # one rare word
    "quark học sinh",  # a rare word with common ones
    "mùa thu sông núi",  # several mid-frequency words
    "O'Brien c:\\temp 'xin",  # quote and backslash
    "a b",  # repeated bigram
]


def _make_text(rng: random.Random) -> str:
    weights = [1 / (1 + i) ** 0.5 for i in range(len(VOCAB))]
    return " ".join(rng.choices(VOCAB, weights, k=rng.randint(12, 30)))


async def _seed(url: str) -> dict[str, Any]:
    engine = create_async_engine(url)
    rng = random.Random(7)
    vector = "[" + ",".join(["0.1"] * EMBEDDING_DIM) + "]"
    ids: dict[str, Any] = {"mine": [], "stranger": uuid4(), "empty": uuid4()}
    async with engine.begin() as conn:
        for owner, key in ((OWNER, "a"), (OWNER, "b"), (STRANGER, "stranger")):
            book_id = uuid4()
            await conn.execute(
                text("INSERT INTO books (id, title, owner_id) VALUES (:i, 'T', :o)"),
                {"i": book_id, "o": owner},
            )
            texts = [_make_text(rng) for _ in range(90)]
            for pos, special in SPECIAL.items():
                if key != "b" or pos != 2:  # book b has no 'a b' chunk
                    texts[pos] = special
            for ordinal, body in enumerate(texts):
                await conn.execute(
                    text(
                        "INSERT INTO chunks (id, book_id, ordinal, text, page, embedding)"
                        " VALUES (gen_random_uuid(), :b, :o, :t, :p, CAST(:v AS vector))"
                    ),
                    {"b": book_id, "o": ordinal, "t": body, "p": ordinal + 1, "v": vector},
                )
            await refresh_book_stats_raw(conn, book_id)
            if key == "stranger":
                ids["stranger"] = book_id
            else:
                ids["mine"].append(book_id)
        # A book that exists but holds no chunk, and one that does not exist.
        await conn.execute(
            text("INSERT INTO books (id, title, owner_id) VALUES (:i, 'E', :o)"),
            {"i": ids["empty"], "o": OWNER},
        )
        await conn.execute(text(designs.POSTINGS_DDL))
        await conn.execute(text(designs.POSTINGS_BUILD.format(where="")))
    await engine.dispose()
    return ids


async def refresh_book_stats_raw(conn: Any, book_id: UUID) -> None:
    """`refresh_book_stats` takes a session; these are its statements, run on a connection."""
    for statement in _REFRESH:
        await conn.execute(text(statement), {"book_id": book_id})


# Timescale's Postgres 17 image holds pgvector and pg_textsearch 1.6.1. Pinned by digest.
IMAGE = os.environ.get(
    "BM25_TEST_IMAGE",
    "timescale/timescaledb-ha@sha256:0ab10d51606c6193b6bf4eb877f492b3083ba850aaa0e65c80a6f347b653c6ed",
)


@pytest.fixture(scope="module")
def db() -> Iterator[dict[str, Any]]:
    try:
        from testcontainers.community.postgres import PostgresContainer

        container = PostgresContainer(IMAGE, driver="asyncpg").with_command(
            "postgres -c shared_preload_libraries=timescaledb,pg_textsearch"
        )
        container.start()
    except Exception as exc:  # no Docker daemon, or the image cannot be pulled
        pytest.skip(f"no throw-away Postgres: {type(exc).__name__}")
    try:
        url = container.get_connection_url()
        config = Config(str(ROOT / "apps" / "api" / "alembic.ini"))
        config.set_main_option("sqlalchemy.url", url)
        command.upgrade(config, "head")
        ids = asyncio.run(_seed(url))
        yield {"url": url, **ids}
    finally:
        container.stop()


def _engine(db: dict[str, Any]) -> AsyncEngine:
    return create_async_engine(db["url"], connect_args={"server_settings": designs.PGTS_SETTINGS})


# ------------------------------------------------------------------ reference BM25


async def _reference(
    engine: AsyncEngine,
    book_id: UUID,
    query: str,
    k1: float = designs.K1,
    b: float = designs.B,
) -> tuple[dict[UUID, float], dict[UUID, float]]:
    """(scores of the candidate chunks, scores of all chunks that hold a query word), in Python.

    The formula and the rare-word rule of `lexical.py`, written again from the data so that a
    design is checked against something other than the SQL it replaces.
    """
    async with engine.connect() as conn:
        q = {
            r.lexeme: r.qtf
            for r in await conn.execute(
                text(
                    "SELECT lexeme, cardinality(positions) AS qtf"
                    " FROM unnest(to_tsvector('simple', :q) || bigram_tsvector(:q))"
                ),
                {"q": query},
            )
        }
        rows = (
            await conn.execute(
                text(
                    "SELECT c.id, c.token_count, u.lexeme, cardinality(u.positions) AS tf"
                    " FROM chunks c, unnest(c.tsv_bi) u WHERE c.book_id = :b"
                ),
                {"b": book_id},
            )
        ).all()
        lengths = {
            r.id: r.token_count
            for r in (
                await conn.execute(
                    text("SELECT id, token_count FROM chunks WHERE book_id = :b"), {"b": book_id}
                )
            )
        }
    n = len(lengths)
    avgdl = sum(lengths.values()) / n if n else 0.0
    tf: dict[UUID, dict[str, int]] = {}
    df: dict[str, int] = {}
    for r in rows:
        tf.setdefault(r.id, {})[r.lexeme] = r.tf
        df[r.lexeme] = df.get(r.lexeme, 0) + 1
    words = [w for w in q if w in df]
    rare = [w for w in words if df[w] <= designs.RARE_SHARE * n]
    selecting = set(rare or words)
    scores: dict[UUID, float] = {}
    for chunk_id, counts in tf.items():
        total = 0.0
        for w in words:
            f = counts.get(w)
            if not f:
                continue
            idf = math.log(1 + (n - df[w] + 0.5) / (df[w] + 0.5))
            total += q[w] * idf * f * (k1 + 1) / (f + k1 * (1 - b + b * lengths[chunk_id] / avgdl))
        scores[chunk_id] = total
    candidates = {c for c, counts in tf.items() if selecting & counts.keys()}
    return {c: scores[c] for c in candidates}, scores


def _assert_top(found: list[UUID], candidates: dict[UUID, float], limit: int = LIMIT) -> None:
    """`found` is a correct top list: right size, from the candidates, same scores as the best.

    Equal scores may swap places (and may swap which chunk is cut off at the limit), so the check
    compares the scores of the returned chunks to the best scores, not the ids.
    """
    best = sorted(candidates.values(), reverse=True)[:limit]
    assert len(found) == len(best)
    assert set(found) <= candidates.keys()
    assert len(set(found)) == len(found)
    got = [candidates[i] for i in found]
    assert got == pytest.approx(best, rel=1e-9, abs=1e-12)


# ------------------------------------------------------------------ the three designs on our tables


async def _run_today(engine: AsyncEngine, book: UUID, query: str, owner: str) -> list[UUID]:
    async with engine.connect() as conn:
        rows = await conn.execute(designs.BM25_SEARCH, _params(book, query, owner))
        return [r.id for r in rows]


async def _run_fixed(
    engine: AsyncEngine, book: UUID, query: str, owner: str
) -> list[tuple[UUID, float]]:
    async with engine.connect() as conn:
        rows = await conn.execute(designs.FIXED_SEARCH, _params(book, query, owner))
        return [(r.id, r.score) for r in rows]


async def _run_wordlist(
    engine: AsyncEngine, books: list[UUID], query: str, owner: str
) -> dict[UUID, list[tuple[UUID, float]]]:
    params = {
        "query": query,
        "owner_id": owner,
        "book_ids": books,
        "share": designs.RARE_SHARE,
        "k1": designs.K1,
        "b": designs.B,
        "limit": LIMIT,
    }
    out: dict[UUID, list[tuple[UUID, float]]] = {}
    async with engine.connect() as conn:
        for r in await conn.execute(designs.WORDLIST_SEARCH, params):
            out.setdefault(r.book_id, []).append((r.id, r.score))
    return out


def _params(book: UUID, query: str, owner: str) -> dict[str, Any]:
    return {
        "book_id": book,
        "owner_id": owner,
        "query": query,
        "share": designs.RARE_SHARE,
        "k1": designs.K1,
        "b": designs.B,
        "limit": LIMIT,
    }


@pytest.mark.parametrize("query", QUERIES)
async def test_same_top_list_and_scores_as_the_reference(db: dict[str, Any], query: str) -> None:
    engine = _engine(db)
    try:
        wordlist = await _run_wordlist(engine, db["mine"], query, OWNER)
        for book in db["mine"]:
            candidates, _ = await _reference(engine, book, query)
            _assert_top(await _run_today(engine, book, query, OWNER), candidates)
            fixed = await _run_fixed(engine, book, query, OWNER)
            _assert_top([i for i, _ in fixed], candidates)
            for chunk_id, score in fixed:
                assert score == pytest.approx(candidates[chunk_id], rel=1e-9)
            listed = wordlist.get(book, [])
            _assert_top([i for i, _ in listed], candidates)
            for chunk_id, score in listed:
                assert score == pytest.approx(candidates[chunk_id], rel=1e-9)
    finally:
        await engine.dispose()


async def test_word_list_returns_each_book_in_rank_order(db: dict[str, Any]) -> None:
    engine = _engine(db)
    try:
        out = await _run_wordlist(engine, db["mine"], "học sinh sách", OWNER)
        assert set(out) == set(db["mine"])
        for rows in out.values():
            scores = [s for _, s in rows]
            assert scores == sorted(scores, reverse=True)
            assert len(rows) == LIMIT
    finally:
        await engine.dispose()


async def test_a_word_with_no_match_gives_no_rows(db: dict[str, Any]) -> None:
    engine = _engine(db)
    try:
        query = "khôngtồntại"
        for book in db["mine"]:
            assert await _run_today(engine, book, query, OWNER) == []
            assert await _run_fixed(engine, book, query, OWNER) == []
        assert await _run_wordlist(engine, db["mine"], query, OWNER) == {}
        # A book that holds no chunk at all behaves the same.
        assert await _run_today(engine, db["empty"], "sách", OWNER) == []
        assert await _run_fixed(engine, db["empty"], "sách", OWNER) == []
        assert await _run_wordlist(engine, [db["empty"]], "sách", OWNER) == {}
    finally:
        await engine.dispose()


async def test_another_owners_book_gives_nothing(db: dict[str, Any]) -> None:
    engine = _engine(db)
    try:
        book = db["stranger"]
        assert await _run_today(engine, book, "sách", OWNER) == []
        assert await _run_fixed(engine, book, "sách", OWNER) == []
        assert await _run_wordlist(engine, [book], "sách", OWNER) == {}
        # Mixed in one list, only the caller's own books come back.
        mixed = await _run_wordlist(engine, [*db["mine"], book], "sách", OWNER)
        assert set(mixed) == set(db["mine"])
        # The same books are found by their owner.
        assert await _run_today(engine, book, "sách", STRANGER) != []
        assert await _run_wordlist(engine, [book], "sách", STRANGER) != {}
    finally:
        await engine.dispose()


async def test_quotes_and_backslashes_in_the_query_and_the_text(db: dict[str, Any]) -> None:
    """A term with `'` or `\\` must not break the tsquery in designs 1 and 2, nor the equality
    join in design 3, and the chunk that holds them is found."""
    engine = _engine(db)
    try:
        query = "O'Brien c:\\temp 'xin"
        book = db["mine"][0]
        candidates, _ = await _reference(engine, book, query)
        assert candidates
        for found in (
            await _run_today(engine, book, query, OWNER),
            [i for i, _ in await _run_fixed(engine, book, query, OWNER)],
            [i for i, _ in (await _run_wordlist(engine, [book], query, OWNER))[book]],
        ):
            _assert_top(found, candidates)
        # Lexemes that carry a quote or a backslash themselves, as raw words.
        async with engine.connect() as conn:
            for raw in ("it's", "back\\slash", "'", "\\"):
                await conn.execute(
                    designs.FIXED_SEARCH,
                    _params(book, raw, OWNER),
                )
                await conn.execute(designs.BM25_SEARCH, _params(book, raw, OWNER))
    finally:
        await engine.dispose()


# ------------------------------------------------------------------ design 4: terms, then the index


async def test_pgts_tokens_equal_the_lexemes_of_tsv_bi(db: dict[str, Any]) -> None:
    """`bm25_doc` is the book marker plus `pgts_tokens`, and every token survives the parser.

    pg_textsearch parses the text with the index's text search configuration. A bigram lexeme
    'a b' must therefore become one word; every token must parse to exactly itself under `simple`.
    """
    engine = _engine(db)
    try:
        async with engine.begin() as conn:
            await conn.execute(text(designs.PGTS_DDL[1]))  # bm25_book
            await conn.execute(text(designs.PGTS_DDL[2]))  # bm25_doc
            rows = (
                await conn.execute(
                    text(
                        "SELECT c.id, bm25_doc(c.tsv_bi, c.book_id) AS doc,"
                        " bm25_book(c.book_id) AS book,"
                        " (SELECT jsonb_object_agg(u.lexeme, cardinality(u.positions))"
                        "  FROM unnest(c.tsv_bi) u) AS lex"
                        " FROM chunks c WHERE c.book_id = :b LIMIT 60"
                    ),
                    {"b": db["mine"][0]},
                )
            ).all()
            assert rows
            for r in rows:
                marker, *toks = r.doc.split(" ")
                assert marker == r.book
                assert sorted(toks) == designs.pgts_tokens(r.lex)
                parsed = (
                    await conn.execute(
                        text("SELECT array_agg(lexeme) FROM unnest(to_tsvector('simple', :t))"),
                        {"t": r.doc},
                    )
                ).scalar()
                assert sorted(parsed or []) == sorted({marker, *toks})
            await conn.execute(text("DROP FUNCTION bm25_doc(tsvector, uuid)"))
            await conn.execute(text("DROP FUNCTION bm25_book(uuid)"))
    finally:
        await engine.dispose()


def test_pgts_token_joins_the_two_words_of_a_bigram() -> None:
    assert designs.pgts_token("hoc sinh") == "hocqxqsinh"
    assert " " not in designs.pgts_token("a b")
    assert designs.pgts_token("sách") == "sách"
    assert designs.pgts_tokens({"a b": 2, "c": 1}) == ["aqxqb", "aqxqb", "c"]


async def test_pgts_search_finds_the_chunk_and_keeps_the_book_filter(db: dict[str, Any]) -> None:
    engine = _engine(db)
    try:
        async with engine.begin() as conn:
            try:
                for statement in designs.PGTS_DDL:
                    await conn.execute(text(statement))
            except DBAPIError:
                pytest.skip("pg_textsearch is not in this Postgres image")
        params = {"query": "quark zebra", "owner_id": OWNER, "book_ids": db["mine"], "limit": 5}
        async with engine.connect() as conn:
            for books in (db["mine"], db["mine"][:1]):  # the two statements of design 4
                search = designs.pgts_search(len(books))
                mine = {**params, "book_ids": books}
                rows = (await conn.execute(search, mine)).all()
                assert rows
                assert {r.book_id for r in rows} <= set(books)
                scores = [r.score for r in rows]
                assert scores == sorted(scores, reverse=True)
                # Only chunks that hold a query word come back, however short the list.
                rows = (await conn.execute(search, {**mine, "limit": 10_000})).all()
                assert rows
                assert all("zebra" in r.text or "quark" in r.text for r in rows)
                none = {**mine, "query": "khôngtồntại"}
                assert (await conn.execute(search, none)).all() == []
                # Quotes and backslashes in the query do not break the filter.
                for raw in ("it's", "back\\slash c:\\temp", "'", "\\"):
                    await conn.execute(search, {**mine, "query": raw})
            # One search per book, merged by score, ranks like the search over all books.
            for query in ("quark zebra", "zebra", "khôngtồntại"):
                every = {**params, "query": query, "limit": 10_000}
                many = (await conn.execute(designs.PGTS_SEARCH_MANY, every)).all()
                union = (await conn.execute(designs.pgts_union(len(db["mine"])), every)).all()
                assert [r.score for r in union] == [r.score for r in many]
                assert {r.id for r in union} == {r.id for r in many}
            other = {**params, "book_ids": [db["stranger"]]}
            assert (await conn.execute(designs.PGTS_SEARCH_ONE, other)).all() == []
            assert (await conn.execute(designs.pgts_union(1), other)).all() == []
            assert (await conn.execute(designs.PGTS_SEARCH_MANY, other)).all() == []
            # A long question stays within the 64 words that are filtered inside the index.
            long = " ".join(f"word{i}" for i in range(100)) + " zebra"
            count = text("SELECT numnode(bm25_filter(:q, :b))")
            nodes = (await conn.execute(count, {"q": long, "b": db["mine"][0]})).scalar_one()
            assert (nodes + 1) // 2 == designs.FILTER_WORDS + 1
    finally:
        await engine.dispose()
