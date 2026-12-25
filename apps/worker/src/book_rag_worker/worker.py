"""Wires the Procrastinate app, the ingestion task and the providers together."""

import asyncio
import uuid
from dataclasses import dataclass
from datetime import timedelta

import procrastinate
from sqlalchemy.ext.asyncio import AsyncEngine

from book_rag.providers import Embedder, FakeEmbedder, OllamaEmbedder
from book_rag.reading import OllamaPageReader, PageReader, TesseractReader
from book_rag_api.db import create_engine
from book_rag_api.jobs import INGEST_TASK, create_queue
from book_rag_api.models import EMBEDDING_DIM
from book_rag_api.storage import S3Storage
from book_rag_worker.config import WorkerSettings
from book_rag_worker.ingest import (
    MAX_RETRIES,
    ReadPdf,
    TransientIngestionError,
    fail_stuck_jobs,
    run_ingestion,
)
from book_rag_worker.storage import LocalStorage


def create_reader(settings: WorkerSettings) -> ReadPdf:
    if settings.s3_endpoint_url:
        return S3Storage(
            endpoint_url=settings.s3_endpoint_url,
            bucket=settings.s3_bucket,
            access_key=settings.s3_access_key,
            secret_key=settings.s3_secret_key,
            region=settings.s3_region,
        ).read_blocking
    return LocalStorage(settings.storage_dir).read


def create_embedder(settings: WorkerSettings) -> Embedder:
    if settings.embedding_provider == "fake":
        return FakeEmbedder(EMBEDDING_DIM)
    if settings.embedding_provider == "ollama":
        return OllamaEmbedder(settings.embedding_model, EMBEDDING_DIM, settings.ollama_url)
    raise ValueError(f"unknown embedding provider {settings.embedding_provider!r}")


def create_page_reader(settings: WorkerSettings) -> PageReader | None:
    if settings.page_reader == "tesseract":
        return TesseractReader(settings.tesseract_languages, settings.tesseract_command)
    if settings.page_reader == "ollama":
        return OllamaPageReader(
            settings.page_reader_model, settings.ollama_url, settings.page_reader_timeout
        )
    return None


class RetryStrategy(procrastinate.RetryStrategy):
    """Transient errors are retried with backoff (a bad PDF is not). A job cut off by a worker
    shutdown is also retried, at once and without using up an attempt's backoff: it did
    nothing wrong (#228)."""

    def get_retry_decision(
        self, *, exception: BaseException, job: procrastinate.jobs.Job
    ) -> procrastinate.RetryDecision | None:
        if isinstance(exception, asyncio.CancelledError | procrastinate.exceptions.JobAborted):
            return procrastinate.RetryDecision()
        return super().get_retry_decision(exception=exception, job=job)


HEARTBEAT_INTERVAL = 10.0  # seconds between two signs of life in the database


def dead_after(shutdown_timeout: float) -> float:
    """Seconds without a sign of life after which a worker counts as dead.

    A stopping worker sends none while its last jobs finish, so a healthy one can be silent for
    the shutdown time plus one interval. The other interval is margin.
    """
    return shutdown_timeout + 2 * HEARTBEAT_INTERVAL


@dataclass(frozen=True, slots=True)
class Worker:
    app: procrastinate.App
    engine: AsyncEngine
    # Seconds the running jobs may take to finish after a stop request.
    shutdown_timeout: float = 20.0
    concurrency: int = 1  # jobs at once
    # Finding the jobs of killed workers (`recovery`). All in seconds; tests shorten them.
    heartbeat_interval: float = HEARTBEAT_INTERVAL
    dead_after: float = dead_after(20.0)
    recovery_interval: float = 15.0  # longer than a heartbeat, so a live worker shows up between


def build_worker(
    settings: WorkerSettings,
    *,
    embedder: Embedder | None = None,
    read_pdf: ReadPdf | None = None,
    page_reader: PageReader | None = None,
) -> Worker:
    """Providers default to the ones in `settings`; tests pass fakes."""
    app = create_queue(settings.database_url)
    engine = create_engine(settings.database_url)
    embedder = embedder or create_embedder(settings)
    read_pdf = read_pdf or create_reader(settings)
    page_reader = page_reader or create_page_reader(settings)

    # Only transient errors are retried; a bad PDF fails at once (run_ingestion records it).
    retry = RetryStrategy(
        max_attempts=MAX_RETRIES, exponential_wait=3, retry_exceptions=[TransientIngestionError]
    )

    @app.task(name=INGEST_TASK, pass_context=True, retry=retry)
    async def ingest_book(context: procrastinate.JobContext, job_id: str) -> None:
        await run_ingestion(
            engine,
            uuid.UUID(job_id),
            read_pdf,
            embedder,
            settings.embed_batch_size,
            attempts=context.job.attempts,
            page_reader=page_reader,
        )

    @app.periodic(cron="*/5 * * * *")
    @app.task(name="fail_stuck_jobs")
    async def sweep_stuck_jobs(timestamp: int) -> None:
        await fail_stuck_jobs(engine, timedelta(minutes=settings.stuck_job_minutes))

    return Worker(
        app,
        engine,
        settings.shutdown_timeout,
        settings.worker_concurrency,
        dead_after=dead_after(settings.shutdown_timeout),
    )
