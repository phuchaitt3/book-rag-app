"""The worker: a Celery app whose task runs one ingestion job, and the timer of the repair loop.

Each job runs in a process of Celery's pool. That process keeps one event loop, database pool and
Redis client for all its jobs, made on its first job, so nothing open is copied into it from the
main process. The main process only hands out messages, runs `repair` on its timer, and starts
the check of the vectors (vector_check.py) as a program of its own.
"""

import asyncio
import logging
import os
import signal
import subprocess
import sys
import uuid
from collections.abc import Coroutine
from dataclasses import dataclass, field
from datetime import timedelta
from functools import partial
from typing import TYPE_CHECKING, Any, ClassVar

from celery import Celery, bootsteps, signals
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from book_rag.providers import (
    CloudflareEmbedder,
    Embedder,
    FakeEmbedder,
    FallbackEmbedder,
    OllamaEmbedder,
)
from book_rag.reading import OllamaPageReader, PageReader, TesseractReader
from book_rag_api.db import create_engine
from book_rag_api.jobs import INGEST_TASK, create_queue, send_ingestion
from book_rag_api.models import EMBEDDING_DIM, IngestionJob
from book_rag_api.rate_limit import short_timeout_redis
from book_rag_api.stand_in import stand_in_report
from book_rag_api.storage import S3Storage
from book_rag_api.tracing import OtelTracer, build_tracing, instrument_engine
from book_rag_api.vector_index import VectorIndex
from book_rag_worker import ingest
from book_rag_worker.config import WorkerSettings
from book_rag_worker.ingest import ReadPdf, return_to_queue, run_ingestion
from book_rag_worker.lease import take_lease
from book_rag_worker.repair import repair_within
from book_rag_worker.storage import LocalStorage
from book_rag_worker.vector_copy import copy_book

if TYPE_CHECKING:
    from opentelemetry.sdk.trace import TracerProvider

log = logging.getLogger(__name__)

CHECK_STOP_TIMEOUT = 5.0  # seconds for the check of the vectors to end at a stop


def create_job_engine(database_url: str) -> AsyncEngine:
    """One connection, no more: a job does one thing in the database at a time. So a worker opens at
    most one for each of its jobs and one for the repair pass. A job that asked for a second while
    it holds the first would wait 30 s and fail (docs/operations/worker-concurrency.md)."""
    return create_engine(database_url, pool_size=1, max_overflow=0)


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
    if settings.embedding_provider == "cloudflare":
        return FallbackEmbedder(
            CloudflareEmbedder(
                settings.cloudflare_account_id, settings.cloudflare_api_token, EMBEDDING_DIM
            ),
            OllamaEmbedder(settings.embedding_model, EMBEDDING_DIM, settings.ollama_url),
            stand_in_report(settings.redis_url),
        )
    raise ValueError(f"unknown embedding provider {settings.embedding_provider!r}")


def create_page_reader(settings: WorkerSettings) -> PageReader | None:
    if settings.page_reader == "tesseract":
        return TesseractReader(settings.tesseract_languages, settings.tesseract_command)
    if settings.page_reader == "ollama":
        return OllamaPageReader(
            settings.page_reader_model, settings.ollama_url, settings.page_reader_timeout
        )
    return None


@dataclass(frozen=True, slots=True)
class Timing:
    """All in seconds; tests shorten them."""

    # A run that has not renewed its lease for this long counts as dead. A stopping worker's job
    # process goes on renewing, so the shutdown time need not be added.
    lease: float = 40.0
    renew: float = 10.0
    # Longer than a renewal, so that a live run shows up between two passes.
    repair_interval: float = 15.0
    repair_limit: float = 10.0  # a pass holds up the main process, so it is cut off here
    broker_timeout: float = 10.0  # for one answer of Redis to Celery
    # Between two checks of the vectors in Qdrant, over all workers: how long a book can lack
    # vectors after Qdrant lost them. A judgement (ADR 0020).
    check_interval: float = 300.0


async def _cancel(task: "asyncio.Task[Any]") -> None:
    task.cancel()
    await asyncio.wait({task})


@dataclass
class _JobProcess:
    """What one pool process keeps between its jobs."""

    engine: AsyncEngine
    redis: Redis
    provider: "TracerProvider | None"
    loop: asyncio.Runner = field(default_factory=asyncio.Runner)


@dataclass
class Worker:
    app: Celery
    settings: WorkerSettings
    embedder: Embedder
    read_pdf: ReadPdf
    page_reader: PageReader | None
    timing: Timing
    _process: _JobProcess | None = None
    _check: subprocess.Popen[bytes] | None = None

    async def run_job(self, engine: AsyncEngine, redis: Redis, job_id: uuid.UUID) -> float | None:
        """Run the job if it is waiting and no other run has its book. Returns the seconds after
        which it needs a new message, or None. Cancel it to stop: the job is then waiting again."""
        async with AsyncSession(engine) as session:
            job = await session.get(IngestionJob, job_id)
        if job is None or job.status != "queued":
            log.info("message for job %s, which is not waiting; dropped", job_id)
            return None
        lease = await take_lease(
            redis, job.book_id, job_id, seconds=self.timing.lease, renew=self.timing.renew
        )
        if lease is None:  # the repair loop sends the message again
            log.info("the book of job %s is being worked on; message dropped", job_id)
            return None
        work = asyncio.create_task(
            run_ingestion(
                engine,
                job_id,
                self.read_pdf,
                self.embedder,
                self.settings.embed_batch_size,
                self.page_reader,
                partial(self._copy, engine) if self.settings.vector_store == "qdrant" else None,
            )
        )
        keep = asyncio.create_task(lease.keep())
        try:
            await asyncio.wait({work, keep}, return_when=asyncio.FIRST_COMPLETED)
            if not work.done():
                log.warning("another run took the book of job %s; this one stops", job_id)
                await _cancel(work)
                return None
            return work.result()
        except asyncio.CancelledError:
            await _cancel(work)
            log.warning("ingestion job %s interrupted by shutdown; back in the queue", job_id)
            await return_to_queue(engine, job_id)
            raise
        finally:
            await _cancel(keep)
            await lease.release()

    async def _copy(self, engine: AsyncEngine, book_id: uuid.UUID) -> None:
        # A new client for each copy: it belongs to one event loop and to one process, and next to
        # an upload it costs nothing.
        index = VectorIndex(
            self.settings.qdrant_url, keywords=self.settings.keyword_store == "qdrant"
        )
        try:
            await index.ensure()
            await copy_book(engine, index, book_id)
        finally:
            await index.aclose()

    def handle_message(self, job_id: str) -> None:
        """The Celery task. Runs in a pool process (on Windows in the only process)."""
        process = self._process = self._process or self._open()
        try:
            wait, stopped = process.loop.run(
                _until_stopped(self.run_job(process.engine, process.redis, uuid.UUID(job_id)))
            )
            if wait is not None:
                send_ingestion(self.app, uuid.UUID(job_id), countdown=wait)
        except Exception:  # Postgres or Redis is away: the repair loop finds the job later
            log.exception("job %s could not be handled; it is looked at again later", job_id)
            return
        if stopped:
            raise SystemExit(0)  # ends this process; Celery returns the message

    def _open(self) -> _JobProcess:
        provider = build_tracing(
            self.settings.otel_exporter_otlp_endpoint, service_name="book-rag-worker"
        )
        engine = create_job_engine(self.settings.database_url)
        if provider is not None:
            ingest.set_tracer(OtelTracer.from_provider(provider))
            instrument_engine(engine, provider)
        return _JobProcess(engine, short_timeout_redis(self.settings.redis_url), provider)

    def flush_traces(self, **_: object) -> None:
        if self._process is not None and self._process.provider is not None:
            self._process.provider.shutdown()

    def repair(self) -> None:
        """One pass of the repair loop, on the timer of the main process."""
        try:
            for job_id in asyncio.run(self._repair()):
                send_ingestion(self.app, job_id)
        except Exception:  # Postgres or Redis is away: the next pass tries again
            log.exception("the repair pass failed")

    async def _repair(self) -> list[uuid.UUID]:
        # Opened and closed here: a pool process is a copy of this one, open connections included.
        engine = create_job_engine(self.settings.database_url)
        # Not `short_timeout_redis`: it reads the whole queue, and `repair_limit` ends a slow pass.
        redis = Redis.from_url(
            self.settings.redis_url,
            socket_timeout=self.timing.broker_timeout,
            socket_connect_timeout=self.timing.broker_timeout,
        )
        try:
            return await repair_within(
                engine,
                redis,
                interval=self.timing.repair_interval,
                stuck_after=timedelta(minutes=self.settings.stuck_job_minutes),
                limit=self.timing.repair_limit,
            )
        finally:
            await redis.aclose()
            await engine.dispose()

    def start_check(self) -> None:
        """Start a check of the vectors, on the timer of the main process, unless the last one
        still runs. The program itself sees to it that the workers take turns."""
        if self._check is not None:
            code = self._check.poll()
            if code is None:
                return
            if code != 0:  # it logs its own reason, unless it was killed
                log.warning("the last check of the vectors ended with exit code %s", code)
        # In the environment and not as arguments, which other users of the machine can read.
        settings = {
            "DATABASE_URL": self.settings.database_url,
            "REDIS_URL": self.settings.redis_url,
            "QDRANT_URL": self.settings.qdrant_url,
        }
        every = str(self.timing.check_interval)
        try:
            self._check = subprocess.Popen(
                [sys.executable, "-m", "book_rag_worker.vector_check", "--every", every],
                env={**os.environ, **settings},
            )
        except OSError:  # no memory or no process left; the next turn tries again
            self._check = None
            log.exception("could not start the check of the vectors")

    def end_check(self) -> None:
        """At a stop. The next check goes on where this one was."""
        if self._check is None or self._check.poll() is not None:
            return
        self._check.terminate()
        try:
            self._check.wait(CHECK_STOP_TIMEOUT)
        except subprocess.TimeoutExpired:
            self._check.kill()
            self._check.wait()

    def start(self) -> int:
        """Work until SIGTERM or SIGINT; returns the exit code.

        A stop takes no new job and gives the running ones `shutdown_timeout` seconds; one still
        running then is cancelled and returned to the queue.
        """
        program = self.app.Worker(
            pool="solo" if sys.platform == "win32" else "prefork",
            concurrency=self.settings.worker_concurrency,
            quiet=True,
            without_gossip=True,
            without_mingle=True,
            without_heartbeat=True,
        )
        program.start()
        return int(program.exitcode or 0)


async def _until_stopped(
    work: Coroutine[Any, Any, float | None],
) -> tuple[float | None, bool]:
    """The result of `work`, and whether a stop signal cut it off."""
    task = asyncio.create_task(work)
    if sys.platform == "win32":  # no such signals there; Ctrl+C ends the process
        return await task, False
    loop = asyncio.get_running_loop()
    stopped = False

    def stop() -> None:
        nonlocal stopped
        stopped = True
        task.cancel()

    # Celery sends one or the other, depending on REMAP_SIGTERM.
    numbers = (signal.SIGTERM, signal.SIGQUIT)
    before = {number: signal.getsignal(number) for number in numbers}
    for number in numbers:
        loop.add_signal_handler(number, stop)
    try:
        return await task, stopped
    except asyncio.CancelledError:
        if not stopped:
            raise
        return None, True
    finally:
        for number, handler in before.items():
            loop.remove_signal_handler(number)  # this alone would leave the default: to die
            signal.signal(number, handler)


def _keep_our_logging(**_: object) -> None:
    """A receiver of this signal stops Celery from setting up its own logging."""


def build_worker(
    settings: WorkerSettings,
    *,
    embedder: Embedder | None = None,
    read_pdf: ReadPdf | None = None,
    page_reader: PageReader | None = None,
    timing: Timing | None = None,
) -> Worker:
    """Providers default to the ones in `settings`; tests pass fakes."""
    timing = timing or Timing()
    app = create_queue(settings.redis_url, socket_timeout=timing.broker_timeout)
    app.conf.update(
        worker_soft_shutdown_timeout=settings.shutdown_timeout,
        broker_connection_max_retries=None,  # wait for Redis as long as it takes
        worker_enable_remote_control=False,
        worker_proc_alive_timeout=60.0,  # a busy machine may need more than the default 4 s
    )
    worker = Worker(
        app,
        settings,
        embedder or create_embedder(settings),
        read_pdf or create_reader(settings),
        page_reader or create_page_reader(settings),
        timing,
    )

    @app.task(name=INGEST_TASK)  # type: ignore[untyped-decorator]
    def ingest_book(job_id: str) -> None:
        worker.handle_message(job_id)

    class RepairTimer(bootsteps.StartStopStep):  # type: ignore[misc]
        requires: ClassVar = {"celery.worker.components:Timer"}

        def start(self, parent: Any) -> None:
            parent.timer.call_repeatedly(worker.timing.repair_interval, worker.repair)

    class VectorCheckTimer(bootsteps.StartStopStep):  # type: ignore[misc]
        requires: ClassVar = {"celery.worker.components:Timer"}

        def start(self, parent: Any) -> None:
            worker.start_check()
            parent.timer.call_repeatedly(worker.timing.check_interval, worker.start_check)

        def stop(self, parent: Any) -> None:
            worker.end_check()

        terminate = stop  # Celery calls this one instead when it is told to hurry

    app.steps["worker"].add(RepairTimer)
    if settings.vector_store == "qdrant":
        app.steps["worker"].add(VectorCheckTimer)
    signals.setup_logging.connect(_keep_our_logging)
    signals.worker_process_shutdown.connect(worker.flush_traces, weak=False)
    return worker
