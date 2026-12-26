"""An upload hands its job to the queue in Redis, and is accepted without Redis too (#502)."""

import asyncio
import time
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager

import pytest
from httpx import ASGITransport, AsyncClient, Response
from redis.asyncio import Redis
from test_books import FakeStorage, database_url, make_pdf  # noqa: F401
from testcontainers.community.redis import RedisContainer
from throwaway_db import redis_container, redis_url, start_again

from book_rag_api.auth import DEV_OWNER, DEV_USER_HEADER
from book_rag_api.config import Settings
from book_rag_api.jobs import JOB_ID_HEADER, QUEUE_NAME, SEND_LIMIT_S
from book_rag_api.main import create_app

PDF = make_pdf(1)


@pytest.fixture
def broker() -> Iterator[RedisContainer]:
    with redis_container() as container:
        yield container


@asynccontextmanager
async def api(database_url: str, redis: str) -> AsyncIterator[AsyncClient]:  # noqa: F811
    settings = Settings(
        environment="test",
        database_url=database_url,
        redis_url=redis,
        vector_store="postgres",
        max_unfinished_books=0,
    )
    app = create_app(settings, storage=FakeStorage())
    async with (
        app.router.lifespan_context(app),
        AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
            headers={DEV_USER_HEADER: DEV_OWNER},
        ) as client,
    ):
        yield client


async def upload(client: AsyncClient) -> Response:
    return await client.post("/books", files={"file": ("a.pdf", PDF, "application/pdf")})


async def messages(url: str) -> list[str]:
    async with Redis.from_url(url) as redis:
        return [str(m) for m in await redis.lrange(QUEUE_NAME, 0, -1)]


async def test_an_upload_sends_one_message_with_its_job_id(
    database_url: str,  # noqa: F811
    broker: RedisContainer,
) -> None:
    async with api(database_url, redis_url(broker)) as client:
        answer = await upload(client)
    sent = await messages(redis_url(broker))
    assert answer.status_code == 201
    assert len(sent) == 1
    assert JOB_ID_HEADER in sent[0] and answer.json()["job_id"] in sent[0]


async def test_uploads_are_accepted_while_redis_is_away_and_send_again_when_it_is_back(
    database_url: str,  # noqa: F811
    broker: RedisContainer,
) -> None:
    container = broker.get_wrapped_container()
    async with api(database_url, redis_url(broker)) as client:
        first = await upload(client)
        await asyncio.to_thread(container.stop)
        for _ in range(2):  # the first finds a dead connection, the second none
            started = time.monotonic()
            answer = await upload(client)
            assert answer.status_code == 201
            assert time.monotonic() - started < SEND_LIMIT_S + 1
            job = await client.get(f"/ingestion-jobs/{answer.json()['job_id']}")
            assert job.json()["status"] == "queued"

        await asyncio.to_thread(start_again, broker)
        last = await upload(client)
    sent = await messages(redis_url(broker))
    for answer in (first, last):  # the first one was saved to disk
        assert any(answer.json()["job_id"] in message for message in sent)


async def test_an_upload_does_not_wait_long_for_a_redis_that_never_answers(
    database_url: str,  # noqa: F811
) -> None:
    async def silent(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await reader.read()
        writer.close()

    server = await asyncio.start_server(silent, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    async with api(database_url, f"redis://127.0.0.1:{port}/0") as client:
        started = time.monotonic()
        answer = await upload(client)
        took = time.monotonic() - started
    server.close()
    assert answer.status_code == 201
    assert took < 3  # a number of its own: a larger SEND_LIMIT_S must fail here
