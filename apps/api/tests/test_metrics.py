import re
import time
from collections.abc import AsyncIterator, Sequence
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from book_rag.providers import (
    FakeEmbedder,
    FakeLLM,
    LLMLimitReached,
    LLMRefused,
    LLMTimeout,
    LLMUnavailable,
)
from book_rag.retrieval import HybridRetriever, RetrievedChunk
from book_rag_api.config import Settings
from book_rag_api.main import create_app
from book_rag_api.metrics import ANSWER_ERRORS, JobRow, Metrics
from book_rag_api.models import Book
from book_rag_api.routers.chat import answer_events
from book_rag_api.vector_checks import CheckRecord

UNREACHABLE_DB = "postgresql+asyncpg://x:x@127.0.0.1:1/x"


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    app = create_app(Settings(database_url=UNREACHABLE_DB))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c


def sample(text: str, line_start: str) -> float:
    match = re.search(rf"^{re.escape(line_start)} (\S+)$", text, re.MULTILINE)
    assert match, f"no sample {line_start!r} in:\n{text}"
    return float(match.group(1))


async def test_metrics_serves_the_prometheus_text_format(client: AsyncClient) -> None:
    response = await client.get("/metrics")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert "# TYPE http_request_duration_seconds histogram" in response.text
    assert "# TYPE rerank_fallbacks_total counter" in response.text


async def test_a_request_is_counted_under_its_route_template(client: AsyncClient) -> None:
    await client.get("/healthz")
    text = (await client.get("/metrics")).text
    key = 'http_request_duration_seconds_count{method="GET",route="/healthz",status="200"}'
    assert sample(text, key) == 1.0


async def test_unknown_paths_share_one_label(client: AsyncClient) -> None:
    for name in ("a", "b", "c"):
        assert (await client.get(f"/no-such-{name}")).status_code == 404
    text = (await client.get("/metrics")).text
    key = 'http_request_duration_seconds_count{method="GET",route="unmatched",status="404"}'
    assert sample(text, key) == 3.0


async def test_the_metrics_endpoint_does_not_time_itself(client: AsyncClient) -> None:
    await client.get("/metrics")
    assert 'route="/metrics"' not in (await client.get("/metrics")).text


async def test_the_endpoint_is_not_in_the_openapi_document(client: AsyncClient) -> None:
    assert "/metrics" not in (await client.get("/openapi.json")).json()["paths"]


async def test_two_apps_do_not_share_counters() -> None:
    first = create_app(Settings(database_url=UNREACHABLE_DB))
    second = create_app(Settings(database_url=UNREACHABLE_DB))
    async with AsyncClient(transport=ASGITransport(app=first), base_url="http://t") as c:
        await c.get("/healthz")
    async with AsyncClient(transport=ASGITransport(app=second), base_url="http://t") as c:
        assert "/healthz" not in (await c.get("/metrics")).text


class OneChunkSearcher:
    async def vector_search(
        self, book_ids: Sequence[UUID], embedding: Sequence[float], limit: int, *, owner_id: str
    ) -> list[RetrievedChunk]:
        return [RetrievedChunk(id=uuid4(), text="x", page=1, section_path=None)]

    async def text_search(
        self, book_ids: Sequence[UUID], query: str, limit: int, *, owner_id: str
    ) -> list[RetrievedChunk]:
        return []


class DownReranker:
    async def rerank(self, query: str, documents: Sequence[str]) -> list[float]:
        raise TimeoutError


async def test_retrieval_reports_stages_and_a_fallback_into_the_registry() -> None:
    metrics = Metrics()
    retriever = HybridRetriever(
        OneChunkSearcher(), FakeEmbedder(), DownReranker(), observer=metrics
    )
    await retriever.retrieve([uuid4()], "q", owner_id="u")
    text = metrics.render().decode()
    assert sample(text, 'rerank_fallbacks_total{reason="timeout"}') == 1.0
    assert sample(text, "retrieval_duration_seconds_count") == 1.0
    for stage in ("embed", "search", "rerank"):
        assert sample(text, f'retrieval_stage_duration_seconds_count{{stage="{stage}"}}') == 1.0


async def test_first_token_is_timed_for_a_model_answer_only() -> None:
    metrics = Metrics()
    book = Book(id=uuid4(), title="Sach")
    chunk = RetrievedChunk(id=uuid4(), text="x", page=1, section_path=None)
    started = time.perf_counter() - 3.0
    _ = [
        p
        async for p in answer_events(
            FakeLLM("a b c"), book, "q", [chunk], metrics=metrics, started=started
        )
    ]
    _ = [
        p
        async for p in answer_events(
            FakeLLM("a"), book, "q", [], abstain="no_passages", metrics=metrics, started=started
        )
    ]
    text = metrics.render().decode()
    assert sample(text, "chat_first_token_duration_seconds_count") == 1.0
    assert sample(text, "chat_first_token_duration_seconds_sum") >= 3.0


class FailingLLM:
    def __init__(self, error: Exception) -> None:
        self.error = error

    async def stream(self, messages: Sequence[object]) -> AsyncIterator[str]:
        yield "partial"
        raise self.error


async def ask(metrics: Metrics, llm: object) -> str:
    """The name of the last event."""
    chunk = RetrievedChunk(id=uuid4(), text="x", page=1, section_path=None)
    book = Book(id=uuid4(), title="Sach")
    events = [e async for e in answer_events(llm, book, "q", [chunk], metrics=metrics)]  # type: ignore[arg-type]
    return events[-1].split("\n")[0]


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (LLMRefused("401"), "refused"),
        (LLMLimitReached("429"), "limit"),
        (LLMUnavailable("503"), "no_reply"),
        (LLMTimeout("slow"), "no_reply"),
        (TimeoutError(), "no_reply"),
        (ConnectionRefusedError(), "no_reply"),  # what the Ollama adapter raises
        (KeyError("choices"), "other"),
    ],
)
async def test_an_answer_that_ends_in_an_error_is_counted_by_reason(
    error: Exception, reason: str
) -> None:
    metrics = Metrics()
    assert await ask(metrics, FailingLLM(error)) == "event: error"
    text = metrics.render().decode()
    for name in ANSWER_ERRORS:
        expected = 1.0 if name == reason else 0.0
        assert sample(text, f'chat_answer_errors_total{{reason="{name}"}}') == expected
        assert sample(text, f'chat_answer_failures_in_a_row{{reason="{name}"}}') == expected


async def test_a_whole_answer_ends_the_row_of_failures_but_not_the_count() -> None:
    metrics = Metrics()
    for error in (LLMRefused("401"), LLMUnavailable("503"), LLMUnavailable("503")):
        await ask(metrics, FailingLLM(error))
    row = 'chat_answer_failures_in_a_row{reason="no_reply"}'
    assert sample(metrics.render().decode(), row) == 2.0
    assert await ask(metrics, FakeLLM("a b")) == "event: done"
    text = metrics.render().decode()
    assert sample(text, row) == 0.0
    assert sample(text, 'chat_answer_failures_in_a_row{reason="refused"}') == 0.0
    assert sample(text, 'chat_answer_errors_total{reason="no_reply"}') == 2.0


async def test_job_gauges_are_computed_from_the_rows_at_scrape_time() -> None:
    now = datetime.now(UTC)
    rows = [
        JobRow("queued", 2, now - timedelta(seconds=120), None),
        JobRow("running", 1, now - timedelta(seconds=300), now - timedelta(seconds=90)),
        JobRow("failed", 4, now - timedelta(days=1), now - timedelta(days=1)),
    ]

    async def read() -> list[JobRow]:
        return rows

    metrics = Metrics()
    await metrics.refresh_jobs(read)
    text = metrics.render().decode()
    assert sample(text, 'ingestion_jobs{status="queued"}') == 2.0
    assert sample(text, 'ingestion_jobs{status="running"}') == 1.0
    assert sample(text, 'ingestion_jobs{status="failed"}') == 4.0
    assert sample(text, 'ingestion_jobs{status="succeeded"}') == 0.0
    assert 120 <= sample(text, "ingestion_oldest_queued_age_seconds") < 130
    assert 90 <= sample(text, "ingestion_oldest_running_age_seconds") < 100


async def test_a_failing_job_read_drops_the_gauges_but_not_the_endpoint() -> None:
    async def broken() -> list[JobRow]:
        raise OSError("database down")

    metrics = Metrics()
    await metrics.refresh_jobs(broken)
    text = metrics.render().decode()
    assert "ingestion_jobs" not in text
    assert "# TYPE http_request_duration_seconds histogram" in text


async def test_the_age_of_the_last_vector_check_grows_when_its_record_is_lost() -> None:
    age, books = "vector_index_check_age_seconds", "vector_index_books_out_of_step"

    async def found() -> CheckRecord | None:
        return CheckRecord(time.time() - 50, 3)

    async def gone() -> CheckRecord | None:
        return None

    async def broken() -> CheckRecord | None:
        raise OSError("Redis is away")

    metrics = Metrics()
    assert "vector_index" not in metrics.render().decode()  # Postgres is the vector store
    metrics.vector_check.finished_at -= 7  # the process started 7 s ago
    for read in (gone, broken):  # an unknown state counts from the start and is not a 0
        await metrics.refresh_vector_check(read)
        text = metrics.render().decode()
        assert 7 <= sample(text, age) < 17
        assert books not in text
    for read in (found, gone, broken):  # and later from the last record known
        await metrics.refresh_vector_check(read)
        text = metrics.render().decode()
        assert 50 <= sample(text, age) < 60
        assert sample(text, books) == 3


async def test_metrics_endpoint_survives_an_unreachable_database(client: AsyncClient) -> None:
    response = await client.get("/metrics")
    assert response.status_code == 200
    assert "ingestion_jobs" not in response.text
    assert "# TYPE chat_first_token_duration_seconds histogram" in response.text
