import asyncio
import json
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from throwaway_db import postgres, redis_container, redis_url

from book_rag.providers import FakeEmbedder, FakeLLM, Message
from book_rag.retrieval import RetrievedChunk
from book_rag_api.auth import DEV_OWNER, DEV_USER_HEADER
from book_rag_api.config import Settings
from book_rag_api.main import create_app
from book_rag_api.models import EMBEDDING_DIM, Book, Chunk, IngestionJob
from book_rag_api.prompts import NO_PASSAGES_REPLY, NOT_FOUND_REPLY, build_messages
from book_rag_api.routers.chat import sse
from book_rag_api.vector_index import VectorIndex
from book_rag_worker.vector_copy import copy_book

ALEMBIC_INI = Path(__file__).parents[1] / "alembic.ini"

TEXTS = [
    ("Sông Hồng chảy qua Hà Nội", "Chương 1 > Sông ngòi", 3),
    ("Núi Fansipan cao nhất Đông Dương", "Chương 2 > Núi", 7),
]


class StallingLLM:
    async def stream(self, messages: list[Message]) -> AsyncIterator[str]:
        yield "first"
        await asyncio.sleep(10)
        yield "never"


class BrokenEmbedder:
    async def embed(self, texts: list[str]) -> list[list[float]]:
        raise ConnectionError("ollama down")


class SlowEmbedder:
    async def embed(self, texts: list[str]) -> list[list[float]]:
        await asyncio.sleep(10)
        return []


class BrokenLLM:
    async def stream(self, messages: list[Message]) -> AsyncIterator[str]:
        yield "partial"
        raise RuntimeError("model down")


def parse_sse(text: str) -> list[tuple[str, object]]:
    events = []
    for block in text.strip().split("\n\n"):
        lines = block.split("\n")
        events.append(
            (lines[0].removeprefix("event: "), json.loads(lines[1].removeprefix("data: ")))
        )
    return events


@pytest.fixture(scope="module")
def database_url(app_qdrant: str) -> Iterator[str]:
    with postgres() as pg:
        config = Config(str(ALEMBIC_INI))
        url = pg.get_connection_url()
        config.set_main_option("sqlalchemy.url", url)
        command.upgrade(config, "head")
        yield url


async def copy_to_qdrant(engine: AsyncEngine, book_id: UUID) -> None:
    """What the worker does at the end of an upload."""
    index = VectorIndex(Settings().qdrant_url)
    await index.ensure()
    await copy_book(engine, index, book_id)
    await index.aclose()


@pytest.fixture
async def book_id(database_url: str) -> UUID:
    engine = create_async_engine(database_url)
    embedder = FakeEmbedder(EMBEDDING_DIM)
    vectors = await embedder.embed([t for t, _, _ in TEXTS])
    book = Book(id=uuid4(), title="Địa lý Việt Nam", owner_id=DEV_OWNER)
    async with AsyncSession(engine, expire_on_commit=False) as session, session.begin():
        session.add(book)
        await session.flush()
        session.add_all(
            Chunk(book_id=book.id, ordinal=i, text=t, page=p, section_path=s, embedding=v)
            for i, ((t, s, p), v) in enumerate(zip(TEXTS, vectors, strict=True))
        )
    await copy_to_qdrant(engine, book.id)
    await engine.dispose()
    return book.id


async def make_client(
    database_url: str,
    llm: object,
    embedder: object | None = None,
    owner: str = DEV_OWNER,
    **settings: float | str,
) -> AsyncIterator[AsyncClient]:
    app = create_app(
        Settings(  # type: ignore[arg-type]
            environment="test", database_url=database_url, **settings
        ),
        storage=object(),  # type: ignore[arg-type]
        llm=llm,  # type: ignore[arg-type]
        embedder=embedder or FakeEmbedder(EMBEDDING_DIM),  # type: ignore[arg-type]
    )
    async with (
        app.router.lifespan_context(app),
        AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
            headers={DEV_USER_HEADER: owner},
        ) as c,
    ):
        yield c


@pytest.fixture
async def client(database_url: str) -> AsyncIterator[AsyncClient]:
    async for c in make_client(database_url, FakeLLM("Sông Hồng chảy qua Hà Nội [1]")):
        yield c


async def test_streams_citations_then_tokens_then_done(client: AsyncClient, book_id: UUID) -> None:
    response = await client.post(f"/books/{book_id}/chat", json={"question": "sông Hồng ở đâu"})

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    events = parse_sse(response.text)
    names = [name for name, _ in events]
    assert names[0] == "citations"
    assert names[-1] == "done"
    assert set(names[1:-1]) == {"token"}
    answer = "".join(data["text"] for name, data in events if name == "token")  # type: ignore[index]
    assert answer == "Sông Hồng chảy qua Hà Nội [1]"


async def test_citations_name_book_section_and_page(client: AsyncClient, book_id: UUID) -> None:
    response = await client.post(f"/books/{book_id}/chat", json={"question": "sông Hồng Hà Nội"})

    citations = parse_sse(response.text)[0][1]
    assert isinstance(citations, list)
    first = citations[0]
    assert first["number"] == 1
    assert first["book_id"] == str(book_id)
    assert first["book_title"] == "Địa lý Việt Nam"
    assert first["section"] == "Chương 1 > Sông ngòi"
    assert first["page"] == 3


async def test_unknown_book_is_404(client: AsyncClient) -> None:
    response = await client.post(f"/books/{uuid4()}/chat", json={"question": "hi"})

    assert response.status_code == 404


@pytest.mark.parametrize("job_status", ["queued", "running", "failed"])
async def test_book_whose_latest_ingestion_has_not_succeeded_is_409(
    client: AsyncClient, database_url: str, book_id: UUID, job_status: str
) -> None:
    engine = create_async_engine(database_url)
    # Two transactions, so `now()` gives the re-run a later `created_at`.
    for status in ("succeeded", job_status):
        async with AsyncSession(engine) as session, session.begin():
            session.add(IngestionJob(book_id=book_id, status=status))
    await engine.dispose()

    response = await client.post(f"/books/{book_id}/chat", json={"question": "sông Hồng"})

    assert response.status_code == 409
    assert job_status in response.json()["detail"]


async def test_book_whose_latest_ingestion_succeeded_is_answered(
    client: AsyncClient, database_url: str, book_id: UUID
) -> None:
    engine = create_async_engine(database_url)
    async with AsyncSession(engine) as session, session.begin():
        session.add(IngestionJob(book_id=book_id, status="succeeded"))
    await engine.dispose()

    response = await client.post(f"/books/{book_id}/chat", json={"question": "sông Hồng"})

    assert response.status_code == 200


async def test_empty_question_is_rejected(client: AsyncClient, book_id: UUID) -> None:
    response = await client.post(f"/books/{book_id}/chat", json={"question": ""})

    assert response.status_code == 422


async def test_model_failure_ends_with_error_event(database_url: str, book_id: UUID) -> None:
    async for client in make_client(database_url, BrokenLLM()):
        response = await client.post(f"/books/{book_id}/chat", json={"question": "sông Hồng"})

    names = [name for name, _ in parse_sse(response.text)]
    assert names == ["citations", "token", "error"]


async def test_a_failed_answer_is_a_200_that_the_metrics_count(
    database_url: str, book_id: UUID
) -> None:
    async for client in make_client(database_url, BrokenLLM()):
        body = {"question": "Sông Hồng ở đâu?", "book_ids": [str(book_id)]}
        response = await client.post("/chat", json=body)
        metrics = (await client.get("/metrics")).text
    assert response.status_code == 200
    assert 'chat_answer_errors_total{reason="other"} 1.0' in metrics
    assert '{method="POST",route="/chat",status="200"} 1.0' in metrics


async def test_book_without_chunks_replies_without_calling_the_model(
    database_url: str,
) -> None:
    engine = create_async_engine(database_url)
    empty = Book(id=uuid4(), title="Empty", owner_id=DEV_OWNER)
    async with AsyncSession(engine, expire_on_commit=False) as session, session.begin():
        session.add(empty)
    await engine.dispose()

    async for client in make_client(database_url, BrokenLLM()):
        response = await client.post(f"/books/{empty.id}/chat", json={"question": "anything"})

    assert parse_sse(response.text) == [
        ("citations", []),
        ("token", {"text": NO_PASSAGES_REPLY}),
        ("done", {"abstained": True}),
    ]


async def test_best_score_under_the_threshold_abstains_without_calling_the_model(
    database_url: str, book_id: UUID
) -> None:
    # Fused scores are under 0.04, so a threshold of 1 puts every question under it.
    async for client in make_client(database_url, BrokenLLM(), abstain_below_fused=1.0):
        response = await client.post(f"/books/{book_id}/chat", json={"question": "sông Hồng"})
        metrics = (await client.get("/metrics")).text

    assert parse_sse(response.text) == [
        ("citations", []),
        ("token", {"text": NOT_FOUND_REPLY}),
        ("done", {"abstained": True}),
    ]
    assert 'chat_abstentions_total{reason="low_score"} 1.0' in metrics


async def test_threshold_off_answers_and_says_it_did_not_abstain(
    database_url: str, book_id: UUID
) -> None:
    async for client in make_client(database_url, FakeLLM("ok [1]"), abstain_below_fused=None):
        response = await client.post(f"/books/{book_id}/chat", json={"question": "sông Hồng"})

    events = parse_sse(response.text)
    assert events[-1] == ("done", {"abstained": False})
    assert all("score" in c for c in events[0][1])  # type: ignore[attr-defined]


def test_prompt_numbers_passages_and_carries_the_question() -> None:
    chunks = [
        RetrievedChunk(id=uuid4(), text="alpha", page=4, section_path="Ch 1"),
        RetrievedChunk(id=uuid4(), text="beta", page=None, section_path=None),
    ]

    system, user = build_messages("why?", "My Book", chunks)

    assert system.role == "system"
    assert "[1] (Ch 1, page 4)\nalpha" in user.content
    assert "[2]\nbeta" in user.content
    assert "Book: My Book" in user.content
    assert user.content.endswith("Question: why?")


def test_sse_keeps_unicode_readable() -> None:
    assert sse("token", {"text": "Hà Nội"}) == 'event: token\ndata: {"text": "Hà Nội"}\n\n'


async def test_embedder_failure_is_503_not_500(database_url: str, book_id: UUID) -> None:
    async for client in make_client(database_url, FakeLLM("x"), embedder=BrokenEmbedder()):
        response = await client.post(f"/books/{book_id}/chat", json={"question": "sông Hồng"})

    assert response.status_code == 503


async def test_slow_retrieval_is_503(database_url: str, book_id: UUID) -> None:
    async for client in make_client(
        database_url, FakeLLM("x"), embedder=SlowEmbedder(), retrieval_timeout=0.05
    ):
        response = await client.post(f"/books/{book_id}/chat", json={"question": "sông Hồng"})

    assert response.status_code == 503


async def test_stalled_model_ends_with_error_event(database_url: str, book_id: UUID) -> None:
    async for client in make_client(database_url, StallingLLM(), llm_idle_timeout=0.05):
        response = await client.post(f"/books/{book_id}/chat", json={"question": "sông Hồng"})

    names = [name for name, _ in parse_sse(response.text)]
    assert names == ["citations", "token", "error"]


async def test_model_over_total_time_ends_with_error_event(
    database_url: str, book_id: UUID
) -> None:
    async for client in make_client(
        database_url, StallingLLM(), llm_idle_timeout=5, llm_total_timeout=0.05
    ):
        response = await client.post(f"/books/{book_id}/chat", json={"question": "sông Hồng"})

    assert [name for name, _ in parse_sse(response.text)][-1] == "error"


async def test_questions_over_the_rate_limit_are_429(database_url: str, book_id: UUID) -> None:
    async for client in make_client(database_url, FakeLLM("x"), chat_rate_limit=2):
        codes = [
            (await client.post(f"/books/{book_id}/chat", json={"question": "sông"})).status_code
            for _ in range(3)
        ]
        limited = await client.post(f"/books/{book_id}/chat", json={"question": "sông"})

    assert codes == [200, 200, 429]
    assert int(limited.headers["retry-after"]) >= 1


async def test_two_api_copies_give_one_user_one_limit(database_url: str, book_id: UUID) -> None:
    with redis_container() as redis:
        limit = {"chat_rate_limit": 3, "redis_url": redis_url(redis)}
        async for one in make_client(database_url, FakeLLM("x"), **limit):
            async for two in make_client(database_url, FakeLLM("x"), **limit):
                path, body = f"/books/{book_id}/chat", {"question": "sông"}
                codes = [
                    (await client.post(path, json=body)).status_code
                    for client in (one, two, one, two, one)
                ]
                other = await two.post(path, json=body, headers={DEV_USER_HEADER: "someone-else"})

    assert codes == [200, 200, 200, 429, 429]
    assert other.status_code == 404  # counted apart: not limited, just not this user's book


async def test_questions_over_the_answer_limit_are_503_and_places_come_back(
    database_url: str, book_id: UUID
) -> None:
    path, body = f"/books/{book_id}/chat", {"question": "sông"}
    slow = FakeLLM("x", first_token_delay=0.5)
    async for client in make_client(database_url, slow, answer_limit=1, answer_wait=0):
        both = await asyncio.gather(*(client.post(path, json=body) for _ in range(2)))
        unknown = [await client.post(f"/books/{uuid4()}/chat", json=body) for _ in range(2)]
        after = await client.post(path, json=body)
        metrics = (await client.get("/metrics")).text

    assert sorted(r.status_code for r in both) == [200, 503]
    refused = next(r for r in both if r.status_code == 503)
    assert int(refused.headers["retry-after"]) >= 1
    assert [r.status_code for r in unknown] == [404, 404]  # an error gives the place back too
    assert after.status_code == 200
    assert 'chat_answer_places_total{outcome="refused_at_once"} 1.0' in metrics
    assert "chat_answers_in_progress 0.0" in metrics
