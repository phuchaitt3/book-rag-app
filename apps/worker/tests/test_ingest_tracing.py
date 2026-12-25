"""Ingestion spans (#225): one `ingest.job` span with a child per stage."""

from collections.abc import Iterator
from pathlib import Path

import pytest
from jobs_in_db import add_job
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from sqlalchemy.ext.asyncio import AsyncEngine

from book_rag.providers import FakeEmbedder
from book_rag_api.models import EMBEDDING_DIM
from book_rag_api.tracing import OtelTracer, build_tracing
from book_rag_worker import ingest
from book_rag_worker.ingest import run_ingestion


@pytest.fixture
def spans() -> Iterator[InMemorySpanExporter]:
    exporter = InMemorySpanExporter()
    provider = build_tracing(None, exporter=exporter)
    assert provider is not None
    ingest.set_tracer(OtelTracer.from_provider(provider))
    yield exporter
    ingest.set_tracer(None)


async def test_a_job_has_one_span_per_stage_under_the_job_span(
    engine: AsyncEngine, spans: InMemorySpanExporter, storage: Path
) -> None:
    job_id = await add_job(engine)
    pdf = (storage / "book.pdf").read_bytes()
    await run_ingestion(engine, job_id, lambda _key: pdf, FakeEmbedder(EMBEDDING_DIM))

    finished = {s.name: s for s in spans.get_finished_spans()}
    stages = {"ingest.parse", "ingest.chunk", "ingest.store", "ingest.embed"}
    assert set(finished) == {"ingest.job", *stages}
    job_span = finished["ingest.job"]
    assert job_span.parent is None
    assert job_span.attributes is not None
    assert job_span.attributes["job_id"] == str(job_id)
    for name in stages:
        parent = finished[name].parent
        assert parent is not None
        assert parent.span_id == job_span.context.span_id
    chunk_attributes = finished["ingest.chunk"].attributes
    assert chunk_attributes is not None
    assert chunk_attributes["chunks"] >= 3  # type: ignore[operator]
