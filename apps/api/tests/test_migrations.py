import asyncio
import unicodedata
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import TextClause, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine
from throwaway_db import postgres

from book_rag_api.models import EMBEDDING_DIM

ALEMBIC_INI = Path(__file__).parents[1] / "alembic.ini"


@pytest.fixture(scope="module")
def database_url() -> Iterator[str]:
    # A fresh database but no extension yet: the migrations must create both.
    with postgres() as pg:
        yield pg.get_connection_url()


def alembic_config(url: str) -> Config:
    config = Config(str(ALEMBIC_INI))
    config.set_main_option("sqlalchemy.url", url)
    return config


async def test_upgrade_creates_extension_and_tables(database_url: str) -> None:
    # env.py calls asyncio.run, so run Alembic off this event loop.
    await asyncio.to_thread(command.upgrade, alembic_config(database_url), "head")

    engine = create_async_engine(database_url)
    try:
        async with engine.begin() as conn:
            extensions = (await conn.execute(text("SELECT extname FROM pg_extension"))).scalars()
            names = set(extensions)
            assert "vector" in names
            assert "pg_textsearch" not in names  # gone since 0012

            tables = (
                await conn.execute(
                    text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
                )
            ).scalars()
            assert {"books", "sections", "chunks", "ingestion_jobs"} <= set(tables)

            indexes = (
                await conn.execute(
                    text("SELECT indexname FROM pg_indexes WHERE tablename='chunks'")
                )
            ).scalars()
            assert "ix_chunks_bm25" not in set(indexes)

            # Insert a chunk, find it by its vector and read its search words.
            vector = "[" + ",".join(["0.1"] * EMBEDDING_DIM) + "]"
            await conn.execute(
                text(
                    "WITH b AS (INSERT INTO books (id, title, owner_id)"
                    " VALUES (gen_random_uuid(), 'T', 'dev-user') RETURNING id)"
                    " INSERT INTO chunks (id, book_id, ordinal, text, embedding)"
                    " SELECT gen_random_uuid(), id, 0, 'Chào thế giới', CAST(:v AS vector) FROM b"
                ),
                {"v": vector},
            )
            nearest = await conn.execute(
                text("SELECT text FROM chunks ORDER BY embedding <=> CAST(:v AS vector) LIMIT 1"),
                {"v": vector},
            )
            assert nearest.scalar_one() == "Chào thế giới"
            words = await conn.execute(text("SELECT bm25_chunk_words(text) FROM chunks"))
            assert {"thế", "giới", "thếqxqgiới"} <= set(words.scalar_one().split())
    finally:
        await engine.dispose()


async def test_downgrade_drops_tables(database_url: str) -> None:
    config = alembic_config(database_url)
    await asyncio.to_thread(command.upgrade, config, "head")
    await asyncio.to_thread(command.downgrade, config, "base")

    engine = create_async_engine(database_url)
    try:
        async with engine.connect() as conn:
            tables = (
                await conn.execute(
                    text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
                )
            ).scalars()
            assert {"books", "chunks"}.isdisjoint(set(tables))
    finally:
        await engine.dispose()


@pytest.mark.parametrize(
    ("table", "constraint"),
    [("chunks", "uq_chunks_book_id_ordinal"), ("sections", "uq_sections_book_id_ordinal")],
)
async def test_ordinals_are_unique_per_book(database_url: str, table: str, constraint: str) -> None:
    await asyncio.to_thread(command.upgrade, alembic_config(database_url), "head")

    engine = create_async_engine(database_url)
    try:
        async with engine.begin() as conn:
            book_id = (
                await conn.execute(
                    text(
                        "INSERT INTO books (id, title, owner_id)"
                        " VALUES (gen_random_uuid(), 'U', 'dev-user') RETURNING id"
                    )
                )
            ).scalar_one()
            if table == "chunks":
                columns, values = "text", "'x'"
            else:
                columns, values = "title, path, level", "'t', 't', 1"
        insert = text(
            f"INSERT INTO {table} (id, book_id, ordinal, {columns}) "
            f"VALUES (gen_random_uuid(), :b, 7, {values})"
        )
        async with engine.begin() as conn:
            await conn.execute(insert, {"b": book_id})
        with pytest.raises(IntegrityError, match=constraint):
            async with engine.begin() as conn:
                await conn.execute(insert, {"b": book_id})
    finally:
        await engine.dispose()


async def test_owner_migration_backfills_the_dev_owner_and_downgrades(database_url: str) -> None:
    config = alembic_config(database_url)
    await asyncio.to_thread(command.downgrade, config, "base")
    await asyncio.to_thread(command.upgrade, config, "0003")  # books exist before owners do

    engine = create_async_engine(database_url)
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text("INSERT INTO books (id, title) VALUES (gen_random_uuid(), 'Old')")
            )

        await asyncio.to_thread(command.upgrade, config, "0004")
        async with engine.begin() as conn:
            owners = (await conn.execute(text("SELECT owner_id FROM books"))).scalars().all()
            assert owners == ["dev-user"]
            indexes = (
                await conn.execute(text("SELECT indexname FROM pg_indexes WHERE tablename='books'"))
            ).scalars()
            assert "ix_books_owner_id" in set(indexes)
        # No default: an insert that forgets the owner fails instead of landing on the dev owner.
        with pytest.raises(IntegrityError, match="owner_id"):
            async with engine.begin() as conn:
                await conn.execute(
                    text("INSERT INTO books (id, title) VALUES (gen_random_uuid(), 'No owner')")
                )

        await asyncio.to_thread(command.downgrade, config, "0003")
        async with engine.begin() as conn:
            columns = (
                await conn.execute(
                    text(
                        "SELECT column_name FROM information_schema.columns"
                        " WHERE table_name = 'books'"
                    )
                )
            ).scalars()
            assert "owner_id" not in set(columns)
            assert (await conn.execute(text("SELECT count(*) FROM books"))).scalar_one() == 1

        # Upgrading again backfills again: the migration runs in both directions.
        await asyncio.to_thread(command.upgrade, config, "head")
        async with engine.begin() as conn:
            owners = (await conn.execute(text("SELECT owner_id FROM books"))).scalars().all()
            assert owners == ["dev-user"]
    finally:
        await engine.dispose()


async def test_keyword_index_migration_keeps_the_books_both_ways(database_url: str) -> None:
    """0009 on a database with books: they are searchable at once, and going back restores the old
    statistics from the stored text."""
    config = alembic_config(database_url)
    await asyncio.to_thread(command.downgrade, config, "base")
    await asyncio.to_thread(command.upgrade, config, "0008")
    old_statistics = text(
        "SELECT (SELECT array_agg(token_count ORDER BY ordinal) FROM chunks),"
        " (SELECT array_agg(term || ':' || df ORDER BY term) FROM book_terms)"
    )

    engine = create_async_engine(database_url)
    try:
        async with engine.begin() as conn:
            book_id = (
                await conn.execute(
                    text(
                        "INSERT INTO books (id, title, owner_id)"
                        " VALUES (gen_random_uuid(), 'Old', 'dev-user') RETURNING id"
                    )
                )
            ).scalar_one()
            for ordinal, body in enumerate(["Sông Hương chảy qua Huế", "Hà Nội là thủ đô"]):
                await conn.execute(
                    text(
                        "INSERT INTO chunks (id, book_id, ordinal, text)"
                        " VALUES (gen_random_uuid(), :b, :o, :t)"
                    ),
                    {"b": book_id, "o": ordinal, "t": body},
                )
            # What the app of 0008 wrote at the end of an upload.
            await conn.execute(
                text(
                    "UPDATE chunks SET token_count ="
                    " (SELECT sum(cardinality(positions)) FROM unnest(tsv_bi))"
                )
            )
            await conn.execute(
                text(
                    "INSERT INTO book_terms SELECT c.book_id, u.lexeme, count(*)"
                    " FROM chunks c, unnest(c.tsv_bi) u GROUP BY 1, 2"
                )
            )
            before = (await conn.execute(old_statistics)).one()
        await engine.dispose()  # each layout gets fresh connections

        best = text(
            "SELECT text FROM chunks ORDER BY bm25_doc(tsv_bi, book_id)"
            " <@> to_bm25query(bm25_words('thủ đô'), 'ix_chunks_bm25') LIMIT 1"
        )
        for target in ("0009", "0008", "0009"):
            step = command.downgrade if target == "0008" else command.upgrade
            await asyncio.to_thread(step, config, target)
            if target == "0008":
                async with engine.connect() as conn:
                    assert (await conn.execute(old_statistics)).one() == before
                await engine.dispose()
            else:
                async with engine.connect() as conn:
                    assert await conn.scalar(best) == "Hà Nội là thủ đô"
                await engine.dispose()
    finally:
        await engine.dispose()


# One of each kind of object that Procrastinate 3.10.0 creates, with its dependencies among them.
# The whole schema (4 tables, 18 functions, 3 types) was dropped in a run by hand (#502).
OLD_QUEUE = """
CREATE TYPE procrastinate_job_status AS ENUM ('todo', 'doing');
CREATE TYPE procrastinate_job_to_defer_v1 AS (queue_name varchar, args jsonb);
CREATE TABLE procrastinate_jobs (
    id bigserial PRIMARY KEY, args jsonb,
    status procrastinate_job_status NOT NULL DEFAULT 'todo'
);
CREATE TABLE procrastinate_events (
    id bigserial PRIMARY KEY, job_id bigint NOT NULL REFERENCES procrastinate_jobs ON DELETE CASCADE
);
CREATE INDEX procrastinate_jobs_todo ON procrastinate_jobs (id) WHERE status = 'todo';
CREATE FUNCTION procrastinate_defer_jobs_v1(jobs procrastinate_job_to_defer_v1[])
    RETURNS bigint[] LANGUAGE sql AS 'SELECT NULL::bigint[]';
CREATE FUNCTION procrastinate_fetch_job_v2(worker_id bigint)
    RETURNS procrastinate_jobs LANGUAGE sql AS 'SELECT * FROM procrastinate_jobs LIMIT 1';
CREATE FUNCTION procrastinate_finish_job_v1(job_id bigint, status procrastinate_job_status)
    RETURNS void LANGUAGE sql AS '';
CREATE FUNCTION procrastinate_events_insert_v1() RETURNS trigger LANGUAGE plpgsql AS
    'BEGIN INSERT INTO procrastinate_events (job_id) VALUES (NEW.id); RETURN NEW; END';
CREATE TRIGGER procrastinate_events_insert AFTER INSERT ON procrastinate_jobs
    FOR EACH ROW EXECUTE FUNCTION procrastinate_events_insert_v1();
INSERT INTO procrastinate_jobs (args) VALUES ('{}');
CREATE FUNCTION procrastination() RETURNS int LANGUAGE sql AS 'SELECT 1';
"""


async def test_queue_migration_drops_the_old_queue_and_keeps_the_waiting_jobs(
    database_url: str,
) -> None:
    """0010 on a database that an old worker has used. The new worker's repair loop finds the
    waiting job by its row."""
    config = alembic_config(database_url)
    await asyncio.to_thread(command.downgrade, config, "base")
    await asyncio.to_thread(command.upgrade, config, "0009")
    left = text(
        "SELECT relname FROM pg_class WHERE relname LIKE '%procrastinat%'"
        " UNION SELECT proname FROM pg_proc WHERE proname LIKE '%procrastinat%'"
        " UNION SELECT typname FROM pg_type WHERE typname LIKE '%procrastinat%'"
    )

    engine = create_async_engine(database_url)
    try:
        async with engine.begin() as conn:
            # The driver's own call: SQLAlchemy sends one statement at a time.
            raw = await conn.get_raw_connection()
            await raw.driver_connection.execute(OLD_QUEUE)  # type: ignore[union-attr]
            await conn.execute(
                text(
                    "WITH b AS (INSERT INTO books (id, title, owner_id)"
                    " VALUES (gen_random_uuid(), 'Old', 'dev-user') RETURNING id)"
                    " INSERT INTO ingestion_jobs (id, book_id, status)"
                    " SELECT gen_random_uuid(), id, 'queued' FROM b"
                )
            )

        await asyncio.to_thread(command.upgrade, config, "0010")
        async with engine.begin() as conn:
            assert set((await conn.execute(left)).scalars()) == {"procrastination"}
            jobs = await conn.execute(text("SELECT status, attempts FROM ingestion_jobs"))
            assert jobs.all() == [("queued", 0)]
            await conn.execute(text("DROP FUNCTION procrastination()"))
    finally:
        await engine.dispose()


async def test_vector_index_migration_keeps_the_vectors_both_ways(database_url: str) -> None:
    """0011 drops only the index, and going back builds it as 0001 did."""
    config = alembic_config(database_url)
    await asyncio.to_thread(command.downgrade, config, "base")
    await asyncio.to_thread(command.upgrade, config, "0010")
    index = text("SELECT indexdef FROM pg_indexes WHERE indexname = 'ix_chunks_embedding_hnsw'")
    vectors = text("SELECT count(embedding) FROM chunks")

    engine = create_async_engine(database_url)
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "WITH b AS (INSERT INTO books (id, title, owner_id)"
                    " VALUES (gen_random_uuid(), 'Old', 'dev-user') RETURNING id)"
                    " INSERT INTO chunks (id, book_id, ordinal, text, embedding)"
                    " SELECT gen_random_uuid(), id, 0, 'x', CAST(:v AS vector) FROM b"
                ),
                {"v": "[" + ",".join(["0.1"] * EMBEDDING_DIM) + "]"},
            )
            before = (await conn.execute(index)).scalar_one()

        await asyncio.to_thread(command.upgrade, config, "0011")
        async with engine.connect() as conn:
            assert (await conn.execute(index)).scalar_one_or_none() is None
            assert (await conn.execute(vectors)).scalar_one() == 1

        await asyncio.to_thread(command.downgrade, config, "0010")
        async with engine.connect() as conn:
            assert (await conn.execute(index)).scalar_one() == before
            assert (await conn.execute(vectors)).scalar_one() == 1
    finally:
        await engine.dispose()


# Vietnamese in both Unicode forms, words that repeat, numbers, addresses, other scripts, no words.
WORD_TEXTS = [
    "Học sinh học, học sinh giỏi; HỌC SINH!",
    unicodedata.normalize("NFD", "Đường Trường Sơn những năm 1959-1975"),
    "Ngô Quyền đánh quân Nam Hán trên sông Bạch Đằng năm 938.",
    "Ông O'Brien đọc c:\\temp\\file_name-v2.txt và 'xin chào' tại http://a.b/c?d=1, me@x.vn",
    "qxq bk1 -3.14 1,000.5 50% a/b/c e-mail state-of-the-art x² ½",
    "漢字 и кириллица ελληνικά 😀 emoji",
    "từ " * 300 + "cuối",
    "... ?! —",
    "",
]


async def test_keyword_search_leaves_postgres_and_the_words_stay_the_same(
    database_url: str,
) -> None:
    """0012 against the words that 0011 sent to Qdrant, for chunks and for questions, both ways."""
    config = alembic_config(database_url)
    await asyncio.to_thread(command.downgrade, config, "base")
    await asyncio.to_thread(command.upgrade, config, "0011")
    # The marker word of the book, which the app cut off, is 34 letters.
    old_chunks = text("SELECT substr(bm25_doc(tsv_bi, book_id), 36) FROM chunks ORDER BY ordinal")
    new_chunks = text("SELECT bm25_chunk_words(text) FROM chunks ORDER BY ordinal")
    questions = text("SELECT bm25_words(text) FROM chunks ORDER BY ordinal")
    engine = create_async_engine(database_url)

    async def read(query: TextClause) -> list[str | None]:
        async with engine.connect() as conn:
            rows = list(await conn.scalars(query))
        await engine.dispose()  # each layout gets fresh connections
        return rows

    try:
        async with engine.begin() as conn:
            book = await conn.scalar(
                text(
                    "INSERT INTO books (id, title, owner_id)"
                    " VALUES (gen_random_uuid(), 'W', 'dev-user') RETURNING id"
                )
            )
            assert await conn.scalar(text("SELECT length(bm25_book(:b))"), {"b": book}) == 34
            await conn.execute(
                text(
                    "INSERT INTO chunks (id, book_id, ordinal, text)"
                    " VALUES (gen_random_uuid(), :b, :o, :t)"
                ),
                [{"b": book, "o": i, "t": t} for i, t in enumerate(WORD_TEXTS)],
            )
        words, asked = await read(old_chunks), await read(questions)
        assert "họcqxqsinh" in (words[0] or "")
        assert words[-2:] == ["", ""]

        await asyncio.to_thread(command.upgrade, config, "0012")
        assert await read(new_chunks) == words
        assert await read(questions) == asked

        await asyncio.to_thread(command.downgrade, config, "0011")
        assert await read(old_chunks) == words
        assert await read(questions) == asked
    finally:
        await engine.dispose()
