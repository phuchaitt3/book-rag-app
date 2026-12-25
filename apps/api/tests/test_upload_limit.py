"""One user may have only so many unfinished books, so nobody waits behind fifty of them (#550)."""

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import AsyncExitStack
from typing import Any
from uuid import uuid4

import procrastinate
import pytest
from httpx import ASGITransport, AsyncClient, Response
from procrastinate import testing
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from test_books import FakeStorage, database_url, event_loop_policy, make_pdf  # noqa: F401

from book_rag_api.auth import DEV_USER_HEADER
from book_rag_api.config import Settings
from book_rag_api.main import create_app
from book_rag_api.models import Book, IngestionJob

PDF = make_pdf(1)
OpenApi = Callable[..., Any]


class MeetingStorage(FakeStorage):
    """Holds each upload at the file store until `uploads` of them are there: all have then passed
    the first look at the limit, and only the one that decides is left."""

    def __init__(self, uploads: int) -> None:
        super().__init__()
        self._barrier = asyncio.Barrier(uploads)

    async def put(self, key: str, data: bytes) -> None:
        await super().put(key, data)
        await self._barrier.wait()


@pytest.fixture
async def open_api(database_url: str) -> AsyncIterator[OpenApi]:  # noqa: F811
    """Starts one more API copy on the same database at each call."""
    async with AsyncExitStack() as stack:

        async def start(storage: FakeStorage, limit: int) -> AsyncClient:
            app = create_app(
                Settings(environment="test", database_url=database_url, max_unfinished_books=limit),
                storage=storage,
                queue=procrastinate.App(connector=testing.InMemoryConnector()),
            )
            await stack.enter_async_context(app.router.lifespan_context(app))
            return await stack.enter_async_context(
                AsyncClient(transport=ASGITransport(app=app), base_url="http://test")
            )

        yield start


@pytest.fixture
async def engine(database_url: str) -> AsyncIterator[AsyncEngine]:  # noqa: F811
    engine = create_async_engine(database_url)
    yield engine
    await engine.dispose()


@pytest.fixture
def owner() -> str:
    return f"reader-{uuid4()}"


async def upload(api: AsyncClient, owner: str) -> Response:
    return await api.post(
        "/books",
        files={"file": ("a.pdf", PDF, "application/pdf")},
        headers={DEV_USER_HEADER: owner},
    )


async def stored(engine: AsyncEngine, owner: str) -> tuple[int, int]:
    """Books and jobs of `owner`."""
    async with AsyncSession(engine) as session:
        books, jobs = (
            await session.execute(
                select(func.count(Book.id.distinct()), func.count(IngestionJob.id))
                .select_from(Book)
                .outerjoin(IngestionJob, IngestionJob.book_id == Book.id)
                .where(Book.owner_id == owner)
            )
        ).one()
    return books, jobs


async def test_a_user_over_the_limit_is_told_why_and_others_are_not_affected(
    open_api: OpenApi, engine: AsyncEngine, owner: str
) -> None:
    storage = FakeStorage()
    api = await open_api(storage, limit=2)
    assert [(await upload(api, owner)).status_code for _ in range(2)] == [201, 201]

    refused = await upload(api, owner)

    assert refused.status_code == 429
    assert refused.json()["detail"] == (
        "you can have 2 books waiting or in progress at a time; "
        "upload this one again when one of them has finished"
    )
    assert await stored(engine, owner) == (2, 2)
    assert len(storage.objects) == 2
    assert (await upload(api, f"other-{uuid4()}")).status_code == 201


@pytest.mark.parametrize(
    ("status", "answer"), [("running", 429), ("succeeded", 201), ("failed", 201)]
)
async def test_a_finished_book_makes_room(
    open_api: OpenApi, engine: AsyncEngine, owner: str, status: str, answer: int
) -> None:
    api = await open_api(FakeStorage(), limit=1)
    job_id = (await upload(api, owner)).json()["job_id"]
    async with AsyncSession(engine) as session:
        await session.execute(
            update(IngestionJob).where(IngestionJob.id == job_id).values(status=status)
        )
        await session.commit()

    assert (await upload(api, owner)).status_code == answer


async def test_a_deleted_book_makes_room(open_api: OpenApi, owner: str) -> None:
    api = await open_api(FakeStorage(), limit=1)
    book_id = (await upload(api, owner)).json()["book"]["id"]
    assert (await upload(api, owner)).status_code == 429

    await api.delete(f"/books/{book_id}", headers={DEV_USER_HEADER: owner})

    assert (await upload(api, owner)).status_code == 201


async def test_uploads_at_the_same_moment_cannot_all_take_the_last_place(
    open_api: OpenApi, engine: AsyncEngine, owner: str
) -> None:
    """Six uploads over two API copies, with one place. The refused ones leave nothing behind."""
    storage = MeetingStorage(uploads=6)
    copies = [await open_api(storage, limit=1) for _ in range(2)]

    answers = await asyncio.gather(*(upload(copies[n % 2], owner) for n in range(6)))

    assert sorted(a.status_code for a in answers) == [201, 429, 429, 429, 429, 429]
    assert await stored(engine, owner) == (1, 1)
    book_id = next(a for a in answers if a.status_code == 201).json()["book"]["id"]
    assert list(storage.objects) == [f"books/{book_id}/original.pdf"]


async def test_zero_turns_the_limit_off(open_api: OpenApi, owner: str) -> None:
    api = await open_api(FakeStorage(), limit=0)
    assert {(await upload(api, owner)).status_code for _ in range(5)} == {201}
