import asyncio
from collections.abc import AsyncIterator, Iterator

import procrastinate
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from procrastinate import testing
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from throwaway_db import postgres

from book_rag_api.config import Settings
from book_rag_api.main import ReadyStatus, create_app, get_health_engine

# Nothing listens on port 1, so connecting fails fast.
UNREACHABLE_DB = "postgresql+asyncpg://x:x@127.0.0.1:1/x"


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    app = create_app(Settings(database_url=UNREACHABLE_DB))
    engine = create_async_engine(UNREACHABLE_DB)
    app.dependency_overrides[get_health_engine] = lambda: engine
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c
    await engine.dispose()


async def test_healthz_is_ok_without_database(client: AsyncClient) -> None:
    response = await client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_readyz_reports_database_down(client: AsyncClient) -> None:
    response = await client.get("/readyz")
    assert response.status_code == 503
    assert response.json() == {"status": "unavailable", "database": "down"}
    assert ReadyStatus.model_validate(response.json())  # the reply matches the documented model


async def test_readyz_ok_matches_the_documented_model(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def up(engine: object) -> None:
        return None

    monkeypatch.setattr("book_rag_api.main.ping", up)
    response = await client.get("/readyz")
    assert response.status_code == 200
    assert ReadyStatus.model_validate(response.json()).database == "up"


@pytest.fixture(scope="module")
def database() -> Iterator[str]:
    with postgres() as container:
        yield container.get_connection_url()


async def fill_pool(engine: AsyncEngine) -> list[object]:
    """Take every connection the requests may use, as an overloaded API does."""
    pool = engine.sync_engine.pool
    most = pool.size() + pool._max_overflow  # type: ignore[attr-defined]
    return [await engine.connect() for _ in range(most)]


def running_app(url: str) -> FastAPI:
    queue = procrastinate.App(connector=testing.InMemoryConnector())
    return create_app(Settings(database_url=url), storage=object(), queue=queue)  # type: ignore[arg-type]


async def test_readyz_is_ok_while_requests_hold_every_connection(database: str) -> None:
    app = running_app(database)
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c,
    ):
        held = await fill_pool(app.state.engine)
        try:
            response = await c.get("/readyz")
        finally:
            for conn in held:
                await conn.close()  # type: ignore[attr-defined]
    assert (response.status_code, response.json()["database"]) == (200, "up")


async def test_readyz_reports_a_database_that_accepts_but_never_answers() -> None:
    """A hung database: only the check's own time limit can notice it."""

    async def silent(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await reader.read()
        writer.close()

    server = await asyncio.start_server(silent, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    app = running_app(f"postgresql+asyncpg://x:x@127.0.0.1:{port}/x")
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c,
    ):
        response = await c.get("/readyz")
    server.close()
    assert (response.status_code, response.json()["database"]) == (503, "down")
