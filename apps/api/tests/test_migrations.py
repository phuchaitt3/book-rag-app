import asyncio
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from throwaway_db import postgres

from book_rag_api.models import EMBEDDING_DIM
from book_rag_api.retrieval import SqlChunkSearcher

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
            assert {"vector", "pg_textsearch"} <= set(extensions)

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
            assert {"ix_chunks_embedding_hnsw", "ix_chunks_bm25"} <= set(indexes)

            # Insert a chunk and find it through both retrieval paths.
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
            full_text = await conn.execute(
                text(
                    "SELECT text FROM chunks ORDER BY bm25_doc(tsv_bi, book_id)"
                    " <@> to_bm25query(bm25_words('thế giới'), 'ix_chunks_bm25') LIMIT 1"
                )
            )
            assert full_text.scalar_one() == "Chào thế giới"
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

        searcher = SqlChunkSearcher(async_sessionmaker(engine))
        for target in ("0009", "0008", "0009"):
            step = command.downgrade if target == "0008" else command.upgrade
            await asyncio.to_thread(step, config, target)
            if target == "0008":
                async with engine.connect() as conn:
                    assert (await conn.execute(old_statistics)).one() == before
                await engine.dispose()
            else:
                found = await searcher.text_search([book_id], "thủ đô", 5, owner_id="dev-user")
                assert [c.text for c in found] == ["Hà Nội là thủ đô"]
                await engine.dispose()
    finally:
        await engine.dispose()
