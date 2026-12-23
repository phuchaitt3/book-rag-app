"""The one-time move of pre-account books to a real user. Needs Docker (a Postgres container)."""

from collections.abc import AsyncIterator
from uuid import uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from test_chat import database_url, event_loop_policy  # noqa: F401

from book_rag_api.auth import DEV_OWNER
from book_rag_api.db import create_engine
from book_rag_api.models import Book
from book_rag_api.move_books import UnknownUser, move_books


@pytest.fixture
async def engine(database_url: str) -> AsyncIterator[AsyncEngine]:  # noqa: F811
    engine = create_engine(database_url)
    async with AsyncSession(engine) as session, session.begin():
        await session.execute(text("DROP SCHEMA IF EXISTS auth CASCADE"))
        await session.execute(text("DELETE FROM books"))
        session.add_all(
            Book(id=uuid4(), title=title, owner_id=owner)
            for title, owner in [("old 1", DEV_OWNER), ("old 2", DEV_OWNER), ("other", "binh")]
        )
    yield engine
    await engine.dispose()


async def add_account(engine: AsyncEngine, user_id: str) -> None:
    """The one column of Better Auth's user table that the command reads."""
    async with engine.begin() as conn:
        await conn.execute(text("CREATE SCHEMA auth"))
        await conn.execute(text('CREATE TABLE auth."user" (id text PRIMARY KEY)'))
        await conn.execute(text('INSERT INTO auth."user" VALUES (:id)'), {"id": user_id})


async def owners(engine: AsyncEngine) -> dict[str, str]:
    async with engine.connect() as conn:
        return {
            title: owner for title, owner in await conn.execute(select(Book.title, Book.owner_id))
        }


async def test_moves_only_the_named_owners_books_and_a_second_run_moves_none(
    engine: AsyncEngine,
) -> None:
    await add_account(engine, "an")
    assert await move_books(engine, from_owner=DEV_OWNER, to_user="an") == 2
    assert await owners(engine) == {"old 1": "an", "old 2": "an", "other": "binh"}
    assert await move_books(engine, from_owner=DEV_OWNER, to_user="an") == 0


@pytest.mark.parametrize("accounts_exist", [True, False])
async def test_an_unknown_user_moves_nothing(engine: AsyncEngine, accounts_exist: bool) -> None:
    if accounts_exist:
        await add_account(engine, "an")
    with pytest.raises(UnknownUser):
        await move_books(engine, from_owner=DEV_OWNER, to_user="typo")
    assert (await owners(engine))["old 1"] == DEV_OWNER
