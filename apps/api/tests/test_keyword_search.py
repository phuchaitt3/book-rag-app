"""The keyword search on pg_textsearch (ADR 0012), against the app's own schema and searcher."""

import asyncio
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine
from throwaway_db import postgres

from book_rag_api.lexical import SEARCH_SETTINGS, search_statement
from book_rag_api.retrieval import SqlChunkSearcher

ALEMBIC_INI = Path(__file__).parents[1] / "alembic.ini"
OWNER, STRANGER = "me", "someone-else"
LIMIT = 30  # what the app asks for

# My two books: 40 passages each, all about rain, plus one special passage.
RAIN = 40
SPECIAL = "Ông O'Brien đọc sách ở c:\\temp\\file và nói 'xin chào' với zebra"
# Other users' passages, all about rain too, and shorter, so they rank above mine.
CROWD = 4000
# And many books of theirs, one passage each, so that my books are few among all books: the planner
# then expects a join from my books to be cheap, and would score their passages outside the index.
CROWD_BOOKS = 200
# Over 63 different words, a one-book search finds passages by the 63 longest only, so the word that
# matches must be among them: a passage that holds only a dropped, shorter word is not found.
LONG_QUESTION = " ".join(f"w{i}" for i in range(100)) + " zebra"

_BOOK = text("INSERT INTO books (id, title, owner_id) VALUES (:id, 'T', :owner)")
_CHUNKS = text(
    "INSERT INTO chunks (id, book_id, ordinal, text)"
    " SELECT gen_random_uuid(), :book, n, format(CAST(:body AS text), n)"
    " FROM generate_series(1, CAST(:count AS int)) n"
)


class Library:
    def __init__(self, url: str) -> None:
        self.url = url
        self.mine = [uuid4(), uuid4()]
        self.stranger = uuid4()
        self.empty = uuid4()


async def _seed(library: Library) -> None:
    engine = create_async_engine(library.url)
    async with engine.begin() as conn:
        for book, owner in (
            *((b, OWNER) for b in library.mine),
            (library.empty, OWNER),
            (library.stranger, STRANGER),
        ):
            await conn.execute(_BOOK, {"id": book, "owner": owner})
        for book in library.mine:
            body = "trời mưa ở làng số %s, sông dâng cao và gió thổi mạnh suốt đêm"
            await conn.execute(_CHUNKS, {"book": book, "body": body, "count": RAIN})
            await conn.execute(
                text(
                    "INSERT INTO chunks (id, book_id, ordinal, text)"
                    " VALUES (gen_random_uuid(), :b, 0, :t)"
                ),
                {"b": book, "t": SPECIAL},
            )
        crowd = {"book": library.stranger, "body": "mưa ngày %s", "count": CROWD}
        await conn.execute(_CHUNKS, crowd)
        for _ in range(CROWD_BOOKS):
            other = uuid4()
            await conn.execute(_BOOK, {"id": other, "owner": STRANGER})
            await conn.execute(_CHUNKS, {"book": other, "body": "nắng ngày %s", "count": 1})
    admin = create_async_engine(library.url, isolation_level="AUTOCOMMIT")
    async with admin.connect() as conn:
        await conn.execute(text("ANALYZE"))
    await admin.dispose()
    await engine.dispose()


@pytest.fixture(scope="module")
def library() -> Iterator[Library]:
    with postgres() as pg:
        built = Library(pg.get_connection_url())
        config = Config(str(ALEMBIC_INI))
        config.set_main_option("sqlalchemy.url", built.url)
        command.upgrade(config, "head")
        asyncio.run(_seed(built))
        yield built


@pytest.fixture
async def engine(library: Library) -> AsyncIterator[AsyncEngine]:
    # One connection, so that a prepared statement is used again by the next search.
    made = create_async_engine(library.url, pool_size=1, max_overflow=0)
    yield made
    await made.dispose()


@pytest.fixture
def searcher(engine: AsyncEngine) -> SqlChunkSearcher:
    return SqlChunkSearcher(async_sessionmaker(engine))


def chosen(library: Library, n_books: int) -> list[UUID]:
    return library.mine[:n_books]


both_statements = pytest.mark.parametrize("n_books", [1, 2])


@both_statements
async def test_a_small_library_among_many_other_chunks_gets_a_full_list(
    library: Library, searcher: SqlChunkSearcher, n_books: int
) -> None:
    """4,000 chunks of another user match better; the search still returns 30 of mine."""
    books = chosen(library, n_books)
    found = await searcher.text_search(books, "mưa", LIMIT, owner_id=OWNER)
    assert len(found) == LIMIT
    assert len({c.id for c in found}) == LIMIT
    assert {c.book_id for c in found} <= set(books)
    # Asked for more than there is: every match, and nothing without the word.
    found = await searcher.text_search(books, "mưa", 1000, owner_id=OWNER)
    assert len(found) == RAIN * n_books
    assert all("mưa" in c.text for c in found)


@both_statements
async def test_another_owners_book_gives_nothing(
    library: Library, searcher: SqlChunkSearcher, n_books: int
) -> None:
    others = [library.stranger, library.empty][:n_books]
    assert await searcher.text_search(others, "mưa", LIMIT, owner_id=OWNER) == []
    assert len(await searcher.text_search(others, "mưa", LIMIT, owner_id=STRANGER)) == LIMIT
    mixed = [*chosen(library, n_books), library.stranger]
    found = await searcher.text_search(mixed, "mưa", LIMIT, owner_id=OWNER)
    assert len(found) == LIMIT
    assert library.stranger not in {c.book_id for c in found}


@both_statements
async def test_a_question_without_a_match_gives_nothing(
    library: Library, searcher: SqlChunkSearcher, n_books: int
) -> None:
    books = chosen(library, n_books)
    for query in ("khôngtồntại", "?!", "_", ""):
        assert await searcher.text_search(books, query, LIMIT, owner_id=OWNER) == []
    empty = [library.empty] * n_books
    assert await searcher.text_search(empty, "mưa", LIMIT, owner_id=OWNER) == []


@both_statements
async def test_quotes_backslashes_and_long_questions(
    library: Library, searcher: SqlChunkSearcher, n_books: int
) -> None:
    books = chosen(library, n_books)
    for query in ("O'Brien c:\\temp 'xin", "zebra", LONG_QUESTION):
        found = await searcher.text_search(books, query, LIMIT, owner_id=OWNER)
        assert {c.text for c in found} == {SPECIAL}, query
        assert len(found) == n_books
    for query in ("it's", "back\\slash", "'", "\\", "a:* & !b | (c <-> d)"):
        await searcher.text_search(books, query, LIMIT, owner_id=OWNER)


async def test_the_filter_stays_within_the_64_words_the_index_takes(
    library: Library, engine: AsyncEngine
) -> None:
    async with engine.connect() as conn:
        nodes = await conn.scalar(
            text("SELECT numnode(bm25_filter(:q, :b))"),
            {"q": LONG_QUESTION, "b": library.mine[0]},
        )
    assert nodes is not None
    assert (nodes + 1) // 2 == 64  # words; the other nodes are the operators between them


@both_statements
async def test_repeated_searches_keep_using_the_index(
    library: Library, engine: AsyncEngine, searcher: SqlChunkSearcher, n_books: int
) -> None:
    """Postgres may replace a prepared statement's plan after five runs by one made without the
    question's words, which cannot filter inside the index."""
    books = chosen(library, n_books)
    for _ in range(20):
        await searcher.text_search(books, "mưa", LIMIT, owner_id=OWNER)
    statement = search_statement(n_books)
    params = {"book_ids": books, "owner_id": OWNER, "query": "mưa", "limit": LIMIT}
    async with engine.connect() as conn:
        plans = (
            await conn.execute(
                text(
                    "SELECT generic_plans, custom_plans FROM pg_prepared_statements"
                    " WHERE statement LIKE '%to_bm25query%' AND statement NOT LIKE '%pg_prepared%'"
                )
            )
        ).all()
        assert [(p.generic_plans, p.custom_plans >= 20) for p in plans] == [(0, True)]
        await conn.execute(SEARCH_SETTINGS)
        explain = await conn.execute(text("EXPLAIN " + statement.text), params)
        plan = "\n".join(explain.scalars())
    # Every passage is scored inside the index: no join from the books to their chunks.
    assert "Index Scan using ix_chunks_bm25" in plan
    assert "on chunks" not in plan.replace("using ix_chunks_bm25 on chunks", "")
    if n_books == 1:
        assert "Index Cond" in plan or "bk" in plan


async def test_the_settings_end_with_the_search(
    library: Library, engine: AsyncEngine, searcher: SqlChunkSearcher
) -> None:
    await searcher.text_search(library.mine, "mưa", LIMIT, owner_id=OWNER)
    async with engine.connect() as conn:
        assert await conn.scalar(text("SHOW plan_cache_mode")) == "auto"


async def test_index_words_are_the_stored_words(library: Library, engine: AsyncEngine) -> None:
    """Every word of `bm25_doc` survives the index's parser as itself, a pair as one word."""
    async with engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT bm25_book(c.book_id) AS book, bm25_doc(c.tsv_bi, c.book_id) AS doc,"
                    " (SELECT array_agg(replace(u.lexeme, ' ', 'qxq'))"
                    "  FROM unnest(c.tsv_bi) u, generate_series(1, cardinality(u.positions)))"
                    " AS words,"
                    " tsvector_to_array(to_tsvector('simple', bm25_doc(c.tsv_bi, c.book_id)))"
                    " AS parsed FROM chunks c WHERE c.book_id = :b"
                ),
                {"b": library.mine[0]},
            )
        ).all()
    assert len(rows) == RAIN + 1
    for row in rows:
        marker, *words = row.doc.split(" ")
        assert marker == row.book
        assert sorted(words) == sorted(row.words)
        assert set(row.parsed) == {marker, *words}
