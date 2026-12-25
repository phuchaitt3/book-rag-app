"""The ingestion pipeline: PDF bytes -> sections and chunks -> embeddings, with progress."""

import asyncio
import logging
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from urllib.error import HTTPError, URLError

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.exc import InterfaceError, OperationalError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from book_rag.chunking import Chunk as ParsedChunk
from book_rag.chunking import chunk_book
from book_rag.parsing import NoTextError, ParsedBook, parse_pdf
from book_rag.providers import Embedder
from book_rag.reading import PageReader, PageReadError, render_pages
from book_rag.tracing import NoopTracer, Tracer
from book_rag_api.models import EMBEDDING_DIM, Book, Chunk, IngestionJob, PageRead, Section
from book_rag_api.observability import bind_log_context, book_id_var

log = logging.getLogger(__name__)

ReadPdf = Callable[[str], bytes]

# Spans per ingestion stage (#225). `__main__` installs a real tracer when
# OTEL_EXPORTER_OTLP_ENDPOINT is set; until then every span is a no-op.
_tracer: Tracer = NoopTracer()


def set_tracer(tracer: Tracer | None) -> None:
    global _tracer
    _tracer = tracer or NoopTracer()


_MAX_ERROR_CHARS = 2000

# A transient failure is retried this many times (so a job runs at most 3 times). A re-run
# replaces the rows of the earlier attempt, so a retry is safe.
MAX_RETRIES = 2


class TransientIngestionError(Exception):
    """A failure worth retrying (Ollama or the database was briefly unreachable)."""


def is_transient(exc: BaseException) -> bool:
    """Connection errors, timeouts and server-side HTTP errors; bad input is not transient."""
    if isinstance(exc, HTTPError):
        return exc.code >= 500 or exc.code == 429
    return isinstance(
        exc, ConnectionError | TimeoutError | URLError | OperationalError | InterfaceError
    )


def _now() -> datetime:
    return datetime.now(UTC)


def _section_rows(book_id: uuid.UUID, parsed: ParsedBook) -> list[Section]:
    rows: list[Section] = []
    stack: list[Section] = []  # open ancestors, shallowest first
    for ordinal, section in enumerate(parsed.sections):
        while stack and stack[-1].level >= section.level:
            stack.pop()
        pages = [seg.page for seg in section.segments]
        row = Section(
            id=uuid.uuid4(),
            book_id=book_id,
            parent_id=stack[-1].id if stack else None,
            title=section.title,
            path=section.path,
            level=section.level,
            ordinal=ordinal,
            page_start=min(pages),
            page_end=max(pages),
        )
        rows.append(row)
        stack.append(row)
    return rows


def _chunk_rows(
    book_id: uuid.UUID, sections: list[Section], chunks: list[ParsedChunk]
) -> list[Chunk]:
    return [
        Chunk(
            id=uuid.uuid4(),
            book_id=book_id,
            section_id=sections[chunk.section_index].id,
            ordinal=chunk.ordinal,
            text=chunk.text,
            page=chunk.page_start,
            section_path=chunk.section_path,
        )
        for chunk in chunks
    ]


async def _set_pages_read(engine: AsyncEngine, job_id: uuid.UUID, count: int) -> None:
    async with AsyncSession(engine) as session:
        await session.execute(
            update(IngestionJob)
            .where(IngestionJob.id == job_id)
            .values(pages_read=count, progress_at=_now())
        )
        await session.commit()


async def read_flagged_pages(
    engine: AsyncEngine,
    job_id: uuid.UUID,
    book_id: uuid.UUID,
    pdf: bytes,
    flagged: tuple[int, ...],
    reader: PageReader,
) -> dict[int, str]:
    """Text of every flagged page, reading only the pages not stored yet for this reader.

    Each page is stored as soon as it is read (key: book, page, reader, reader version), so a
    retry or a re-run continues where the last attempt stopped and never duplicates a row. A
    page that fails to render or read is logged and left out; the book goes on without it, and
    a later run tries it again. A page that reads as empty is stored and is not an error.
    """
    async with AsyncSession(engine) as session:
        rows = await session.execute(
            select(PageRead.page, PageRead.text).where(
                PageRead.book_id == book_id,
                PageRead.reader == reader.name,
                PageRead.reader_version == reader.version,
                PageRead.page.in_(flagged),
            )
        )
        texts = {page: text for page, text in rows}
    await _set_pages_read(engine, job_id, len(texts))
    todo = [page for page in flagged if page not in texts]
    pages = iter(render_pages(pdf, todo))
    while (rendered := await asyncio.to_thread(next, pages, None)) is not None:
        if rendered.image is None:
            log.warning(
                "page %s of book %s not rendered: %s", rendered.page, book_id, rendered.error
            )
            continue
        try:
            text = await asyncio.to_thread(reader.read, rendered.image)
        except PageReadError as exc:
            log.warning("page %s of book %s not read: %s", rendered.page, book_id, exc)
            continue
        async with AsyncSession(engine) as session:
            await session.merge(
                PageRead(
                    book_id=book_id,
                    page=rendered.page,
                    reader=reader.name,
                    reader_version=reader.version,
                    text=text,
                )
            )
            await session.commit()
        texts[rendered.page] = text
        await _set_pages_read(engine, job_id, len(texts))
    return texts


async def _set_stage(engine: AsyncEngine, job_id: uuid.UUID, stage: str) -> None:
    async with AsyncSession(engine) as session:
        await session.execute(
            update(IngestionJob).where(IngestionJob.id == job_id).values(stage=stage)
        )
        await session.commit()


async def _fail(engine: AsyncEngine, job_id: uuid.UUID, error: str) -> None:
    async with AsyncSession(engine) as session:
        await session.execute(
            update(IngestionJob)
            .where(IngestionJob.id == job_id)
            .values(status="failed", error=error[:_MAX_ERROR_CHARS], finished_at=_now())
        )
        await session.commit()


async def _requeue(engine: AsyncEngine, job_id: uuid.UUID, error: str) -> None:
    async with AsyncSession(engine) as session:
        await session.execute(
            update(IngestionJob).where(IngestionJob.id == job_id).values(**_queued_again(error))
        )
        await session.commit()


def _queued_again(error: str) -> dict[str, object]:
    """Column values of a job that goes back to the queue. `progress_at` restarts the sweep's
    clock: a job created over an hour ago would otherwise be failed while it waits its turn."""
    return {
        "status": "queued",
        "stage": None,
        "error": error[:_MAX_ERROR_CHARS],
        "finished_at": None,
        "progress_at": _now(),
    }


async def close_dead_run(engine: AsyncEngine, job_id: uuid.UUID, *, run_again: bool) -> bool:
    """Record that the worker of this job was killed: `queued` to run again, else `failed`.

    False when nothing is left to do, because the job had succeeded or its book was deleted.
    """
    if run_again:
        values = _queued_again("the worker was killed; will run again")
    else:
        error = f"the worker was killed; not run again after {MAX_RETRIES + 1} starts"
        values = {"status": "failed", "error": error, "finished_at": _now()}
    async with AsyncSession(engine) as session:
        result = await session.execute(
            update(IngestionJob)
            .where(IngestionJob.id == job_id, IngestionJob.status != "succeeded")
            .values(**values)
        )
        await session.commit()
        return bool(result.rowcount)  # type: ignore[attr-defined]


async def _job_exists(engine: AsyncEngine, job_id: uuid.UUID) -> bool:
    async with AsyncSession(engine) as session:
        return await session.get(IngestionJob, job_id) is not None


async def fail_stuck_jobs(engine: AsyncEngine, older_than: timedelta) -> int:
    """Fail jobs left `queued` or `running` without progress for longer than `older_than`.

    A running job counts from its last page read (`progress_at`) or its start, whichever is later,
    so a long scan that is still reading pages is not failed and one that stopped reading is.
    Other running jobs count from `started_at`. A queued job counts from its creation, or from
    its return to the queue. Covers a failed `defer_async` and a killed worker with no other to
    take over. If a worker still picks such a job up later, `_run` sets it to `running` again, so
    the sweep never blocks a live job for good.
    """
    cutoff = _now() - older_than
    async with AsyncSession(engine) as session:
        result = await session.execute(
            update(IngestionJob)
            .where(
                or_(
                    (IngestionJob.status == "queued")
                    & (func.greatest(IngestionJob.created_at, IngestionJob.progress_at) < cutoff),
                    (IngestionJob.status == "running")
                    & (func.greatest(IngestionJob.started_at, IngestionJob.progress_at) < cutoff),
                )
            )
            .values(
                status="failed",
                error=f"stuck: no progress for over {older_than}",
                finished_at=_now(),
            )
        )
        await session.commit()
        return int(result.rowcount)  # type: ignore[attr-defined]


async def _run(
    engine: AsyncEngine,
    job_id: uuid.UUID,
    read_pdf: ReadPdf,
    embedder: Embedder,
    batch_size: int,
    page_reader: PageReader | None = None,
) -> None:
    if embedder.dimension != EMBEDDING_DIM:
        raise ValueError(f"embedder dimension {embedder.dimension} != column {EMBEDDING_DIM}")

    async with AsyncSession(engine) as session:
        job = await session.get(IngestionJob, job_id)
        if job is None:
            raise LookupError(f"ingestion job {job_id} not found")
        book = await session.get(Book, job.book_id)
        if book is None or not book.storage_key:
            raise LookupError(f"book of job {job_id} has no uploaded file")
        book_id, title, storage_key = book.id, book.title, book.storage_key
        book_id_var.set(str(book_id))  # run_ingestion resets it when the job ends
        job.status, job.stage, job.error = "running", "parse", None
        job.started_at, job.finished_at = _now(), None
        await session.commit()

    with _tracer.span("ingest.parse", book_id=str(book_id)) as span:
        pdf = await asyncio.to_thread(read_pdf, storage_key)
        # With a reader, an all-flagged book is not an error yet: its pages are read below.
        parsed = await asyncio.to_thread(
            lambda: parse_pdf(pdf, title=title, check_text=page_reader is None)
        )
        span.set_attribute("pages", parsed.page_count)
        span.set_attribute("pages_flagged", len(parsed.flagged_pages))

    async with AsyncSession(engine) as session:
        await session.execute(
            update(IngestionJob)
            .where(IngestionJob.id == job_id)
            .values(pages_flagged=len(parsed.flagged_pages), pages_read=0)
        )
        await session.commit()

    if page_reader is not None:
        if parsed.flagged_pages:
            await _set_stage(engine, job_id, "read")
            with _tracer.span(
                "ingest.read", book_id=str(book_id), pages=len(parsed.flagged_pages)
            ) as span:
                read_text = await read_flagged_pages(
                    engine, job_id, book_id, pdf, parsed.flagged_pages, page_reader
                )
                span.set_attribute("pages_read", len(read_text))
            # Parse again with the read text in place of the thin text layer of those pages.
            parsed = await asyncio.to_thread(
                lambda: parse_pdf(pdf, title=title, read_text=read_text)
            )
        elif not parsed.sections:
            raise NoTextError("no usable text layer found; scanned PDFs need OCR")

    await _set_stage(engine, job_id, "chunk")
    with _tracer.span("ingest.chunk", book_id=str(book_id)) as span:
        chunks = await asyncio.to_thread(chunk_book, parsed)
        span.set_attribute("chunks", len(chunks))
    sections = _section_rows(book_id, parsed)
    chunk_rows = _chunk_rows(book_id, sections, chunks)
    to_embed = [(c.id, c.text) for c in chunk_rows]  # plain values: the ORM rows expire on commit
    # Replace what an earlier attempt stored, so a re-run never duplicates ordinals.
    with _tracer.span("ingest.store", book_id=str(book_id), chunks=len(chunk_rows)):
        async with AsyncSession(engine) as session:
            # The book first: a delete by the reader locks it before its chunks, and taking the
            # two in the other order would let a re-run and a delete block each other.
            await session.execute(
                update(Book).where(Book.id == book_id).values(page_count=parsed.page_count)
            )
            await session.execute(delete(Chunk).where(Chunk.book_id == book_id))
            await session.execute(delete(Section).where(Section.book_id == book_id))
            session.add_all(sections)
            await session.flush()  # sections first: chunks reference them
            session.add_all(chunk_rows)
            await session.flush()
            await session.commit()

    await _set_stage(engine, job_id, "embed")
    with _tracer.span("ingest.embed", book_id=str(book_id), chunks=len(to_embed)) as span:
        batches = 0
        for start in range(0, len(to_embed), batch_size):
            batch = to_embed[start : start + batch_size]
            vectors = await embedder.embed([text for _, text in batch])
            async with AsyncSession(engine) as session:
                await session.execute(
                    update(Chunk),
                    [
                        {"id": id_, "embedding": v}
                        for (id_, _), v in zip(batch, vectors, strict=True)
                    ],
                )
                await session.commit()  # commit per batch so the API shows progress
            batches += 1
        span.set_attribute("batches", batches)

    async with AsyncSession(engine) as session:
        await session.execute(
            update(IngestionJob)
            .where(IngestionJob.id == job_id)
            .values(status="succeeded", stage=None, finished_at=_now())
        )
        await session.commit()


async def run_ingestion(
    engine: AsyncEngine,
    job_id: uuid.UUID,
    read_pdf: ReadPdf,
    embedder: Embedder,
    batch_size: int = 1,
    attempts: int = MAX_RETRIES,
    page_reader: PageReader | None = None,
) -> None:
    """Run one job to the end. A failure is recorded on the job (status `failed`), not raised.

    `attempts` is how many times the job has run before. A transient failure with retries left
    puts the job back to `queued` and raises `TransientIngestionError` for the queue to retry;
    the default means no retries are left. With a `page_reader`, flagged image-only pages are
    read in a `read` stage; without one they are skipped (and an all-flagged book fails).
    """
    book_token = book_id_var.set(None)
    try:
        with bind_log_context(job_id=job_id):
            await _run_and_record(
                engine, job_id, read_pdf, embedder, batch_size, attempts, page_reader
            )
    finally:
        book_id_var.reset(book_token)


async def _run_and_record(
    engine: AsyncEngine,
    job_id: uuid.UUID,
    read_pdf: ReadPdf,
    embedder: Embedder,
    batch_size: int,
    attempts: int,
    page_reader: PageReader | None,
) -> None:
    try:
        with _tracer.span("ingest.job", job_id=str(job_id), attempts=attempts):
            await _run(engine, job_id, read_pdf, embedder, batch_size, page_reader)
    except asyncio.CancelledError:
        # The worker is shutting down and its grace period ran out (#228). Put the job back to
        # `queued` so it is runnable, not left `running` for the stuck-job sweep to fail. The
        # queue retries the task; the next run replaces what this one stored.
        log.warning("ingestion job %s interrupted by shutdown; returned to the queue", job_id)
        await _requeue(engine, job_id, "interrupted by worker shutdown; will run again")
        raise
    except Exception as exc:
        if not await _job_exists(engine, job_id):
            # The reader deleted the book, and its job and chunks went with it (#537). Whichever
            # write or read came next failed, which is what stops the work.
            log.info("ingestion job %s stopped: its book was deleted", job_id)
            return
        message = f"{type(exc).__name__}: {exc}"
        if is_transient(exc) and attempts < MAX_RETRIES:
            log.warning("ingestion job %s hit a transient error, will retry: %s", job_id, message)
            await _requeue(engine, job_id, f"retrying after {message}")
            raise TransientIngestionError(message) from exc
        log.exception("ingestion job %s failed", job_id)
        await _fail(engine, job_id, message)
