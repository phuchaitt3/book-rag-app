"""The ingestion pipeline: PDF bytes -> sections and chunks -> embeddings, with progress."""

import asyncio
import logging
import socket
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.error import HTTPError, URLError

from sqlalchemy import delete, select, update
from sqlalchemy.exc import DBAPIError, InterfaceError, OperationalError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from book_rag.chunking import Chunk as ParsedChunk
from book_rag.chunking import chunk_book
from book_rag.parsing import NoTextError, ParsedBook, parse_pdf
from book_rag.providers import Embedder
from book_rag.reading import PageReader, PageReadError, render_pages
from book_rag.tracing import NoopTracer, Tracer
from book_rag_api.models import EMBEDDING_DIM, Book, Chunk, IngestionJob, PageRead, Section
from book_rag_api.observability import bind_log_context

log = logging.getLogger(__name__)

ReadPdf = Callable[[str], bytes]
# Brings the vector store in line with one finished book (vector_copy.py).
CopyBook = Callable[[uuid.UUID], Awaitable[object]]

# Spans per ingestion stage (#225). `__main__` installs a real tracer when
# OTEL_EXPORTER_OTLP_ENDPOINT is set; until then every span is a no-op.
_tracer: Tracer = NoopTracer()


def set_tracer(tracer: Tracer | None) -> None:
    global _tracer
    _tracer = tracer or NoopTracer()


_MAX_ERROR_CHARS = 2000

# A job is started at most this many times. A re-run replaces the rows of the earlier one, so
# starting again is safe. A run cut off by a worker's own shutdown does not count.
MAX_ATTEMPTS = 3
# Seconds before the next run after a transient failure: this to the power of the runs so far.
RETRY_WAIT_BASE = 3.0
# While embedding, `progress_at` is written at most this often.
PROGRESS_INTERVAL = 10.0
# Seconds a run goes on trying to copy its vectors while a store is away, and between two tries.
# Giving up costs a run, and the next one embeds the whole book again.
COPY_PATIENCE = 600.0
COPY_PAUSE = 5.0
# What Postgres says about itself: connection lost (08), shutting down, crashed or starting (57P).
# SQLAlchemy reports these as a plain `DBAPIError`, or not at all while connecting.
_DATABASE_AWAY = ("08", "57P")


@dataclass(frozen=True, slots=True)
class Run:
    """One run of one job. `started_at` names it: a run writes to its job only while the row still
    has its own start, so a run that was given up cannot overwrite a newer one."""

    job_id: uuid.UUID
    book_id: uuid.UUID
    title: str
    storage_key: str
    started_at: datetime
    attempts: int  # runs so far, this one included


class RunEndedElsewhere(Exception):
    """The job is no longer this run's: its book was deleted, or the repair loop took it back."""


def is_transient(exc: BaseException) -> bool:
    """Connection errors, timeouts and server-side HTTP errors; bad input is not transient."""
    if isinstance(exc, HTTPError):
        return exc.code >= 500 or exc.code == 429
    from_database = exc.orig if isinstance(exc, DBAPIError) else exc
    if str(getattr(from_database, "sqlstate", None)).startswith(_DATABASE_AWAY):
        return True
    # A name that is not found (its container is down), or a plain error: asyncio raises that one
    # when a name has several addresses and all refuse. A missing file has a class of its own.
    if type(exc) in (socket.gaierror, OSError):
        return True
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


async def _write(session: AsyncSession, run: Run, **values: object) -> None:
    """Change the job row of `run`, or raise when the row is no longer this run's."""
    result = await session.execute(
        update(IngestionJob)
        .where(
            IngestionJob.id == run.job_id,
            IngestionJob.status == "running",
            IngestionJob.started_at == run.started_at,
        )
        .values(**values)
    )
    if not result.rowcount:  # type: ignore[attr-defined]
        raise RunEndedElsewhere


async def _update_job(engine: AsyncEngine, run: Run, **values: object) -> None:
    async with AsyncSession(engine) as session:
        await _write(session, run, **values)
        await session.commit()


async def _set_pages_read(engine: AsyncEngine, run: Run, count: int) -> None:
    await _update_job(engine, run, pages_read=count, progress_at=_now())


async def _set_stage(engine: AsyncEngine, run: Run, stage: str) -> None:
    await _update_job(engine, run, stage=stage)


async def read_flagged_pages(
    engine: AsyncEngine,
    run: Run,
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
    book_id = run.book_id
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
    await _set_pages_read(engine, run, len(texts))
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
        await _set_pages_read(engine, run, len(texts))
    return texts


def queued_again(error: str) -> dict[str, object]:
    """Column values of a job that goes back to the queue."""
    return {"status": "queued", "stage": None, "error": error[:_MAX_ERROR_CHARS]}


async def return_to_queue(engine: AsyncEngine, job_id: uuid.UUID) -> None:
    """Give back a job whose worker was told to stop (#228). The run does not count: the job did
    nothing wrong. Call it while holding the lease, so that no other run of the job exists."""
    async with AsyncSession(engine) as session:
        await session.execute(
            update(IngestionJob)
            .where(IngestionJob.id == job_id, IngestionJob.status == "running")
            .values(
                **queued_again("interrupted by worker shutdown; will run again"),
                attempts=IngestionJob.attempts - 1,
            )
        )
        await session.commit()


async def _start(engine: AsyncEngine, job_id: uuid.UUID) -> Run | None:
    """Change the job from `queued` to `running`, or None when it is not waiting any more."""
    started_at = _now()
    async with AsyncSession(engine) as session:
        row = (
            await session.execute(
                update(IngestionJob)
                .where(IngestionJob.id == job_id, IngestionJob.status == "queued")
                .values(
                    status="running",
                    stage="parse",
                    error=None,
                    started_at=started_at,
                    progress_at=None,
                    finished_at=None,
                    attempts=IngestionJob.attempts + 1,
                )
                .returning(IngestionJob.book_id, IngestionJob.attempts)
            )
        ).one_or_none()
        if row is None:
            return None
        book = await session.get(Book, row.book_id)
        if book is None:  # deleted at this moment; its job row goes with it
            return None
        run = Run(job_id, book.id, book.title, book.storage_key or "", started_at, row.attempts)
        await session.commit()
        return run


async def _copy_patiently(engine: AsyncEngine, run: Run, copy: CopyBook) -> None:
    """Only the copy is tried again, because the chunks and their vectors are safe in Postgres."""
    give_up = time.monotonic() + COPY_PATIENCE
    while True:
        try:
            # Raises when the book was deleted or this run was given up, which ends the waiting.
            await _update_job(engine, run, stage="copy", progress_at=_now())
            await copy(run.book_id)
            return
        except Exception as exc:
            if not is_transient(exc) or time.monotonic() >= give_up:
                raise
            log.warning(
                "job %s: the copy is tried again: %s: %s", run.job_id, type(exc).__name__, exc
            )
        await asyncio.sleep(COPY_PAUSE)


async def _run(
    engine: AsyncEngine,
    run: Run,
    read_pdf: ReadPdf,
    embedder: Embedder,
    batch_size: int,
    page_reader: PageReader | None,
    copy: CopyBook | None,
) -> None:
    if embedder.dimension != EMBEDDING_DIM:
        raise ValueError(f"embedder dimension {embedder.dimension} != column {EMBEDDING_DIM}")
    if not run.storage_key:
        raise LookupError(f"book of job {run.job_id} has no uploaded file")
    book_id, title = run.book_id, run.title

    with _tracer.span("ingest.parse", book_id=str(book_id)) as span:
        pdf = await asyncio.to_thread(read_pdf, run.storage_key)
        # With a reader, an all-flagged book is not an error yet: its pages are read below.
        parsed = await asyncio.to_thread(
            lambda: parse_pdf(pdf, title=title, check_text=page_reader is None)
        )
        span.set_attribute("pages", parsed.page_count)
        span.set_attribute("pages_flagged", len(parsed.flagged_pages))

    await _update_job(engine, run, pages_flagged=len(parsed.flagged_pages), pages_read=0)

    if page_reader is not None:
        if parsed.flagged_pages:
            await _set_stage(engine, run, "read")
            with _tracer.span(
                "ingest.read", book_id=str(book_id), pages=len(parsed.flagged_pages)
            ) as span:
                read_text = await read_flagged_pages(
                    engine, run, pdf, parsed.flagged_pages, page_reader
                )
                span.set_attribute("pages_read", len(read_text))
            # Parse again with the read text in place of the thin text layer of those pages.
            parsed = await asyncio.to_thread(
                lambda: parse_pdf(pdf, title=title, read_text=read_text)
            )
        elif not parsed.sections:
            raise NoTextError("no usable text layer found; scanned PDFs need OCR")

    await _set_stage(engine, run, "chunk")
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
            # Then the job, which stays locked until the commit: a run that was given up stops
            # here, and the repair loop cannot give this one up halfway.
            await _write(session, run, stage="embed")
            await session.execute(delete(Chunk).where(Chunk.book_id == book_id))
            await session.execute(delete(Section).where(Section.book_id == book_id))
            session.add_all(sections)
            await session.flush()  # sections first: chunks reference them
            session.add_all(chunk_rows)
            await session.flush()
            await session.commit()

    with _tracer.span("ingest.embed", book_id=str(book_id), chunks=len(to_embed)) as span:
        batches = 0
        reported = time.monotonic()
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
                if time.monotonic() - reported >= PROGRESS_INTERVAL:
                    await _write(session, run, progress_at=_now())
                    reported = time.monotonic()
                await session.commit()  # commit per batch so the API shows progress
            batches += 1
        span.set_attribute("batches", batches)

    if copy is not None:
        with _tracer.span("ingest.copy", book_id=str(book_id), chunks=len(to_embed)):
            await _copy_patiently(engine, run, copy)

    await _update_job(engine, run, status="succeeded", stage=None, finished_at=_now())


async def run_ingestion(
    engine: AsyncEngine,
    job_id: uuid.UUID,
    read_pdf: ReadPdf,
    embedder: Embedder,
    batch_size: int = 1,
    page_reader: PageReader | None = None,
    copy: CopyBook | None = None,
) -> float | None:
    """Run a waiting job once. A failure is recorded on the job (status `failed`), not raised.

    After a transient failure with starts left the job is `queued` again, and the return value is
    the number of seconds to wait before the next run; otherwise it is None. A job that is not
    waiting is left alone. With a `page_reader`, flagged image-only pages are read in a `read`
    stage; without one they are skipped (and an all-flagged book fails). With a `copy`, the job
    succeeds only after the vectors are in the vector store too.

    Cancelling leaves the job `running`: the caller knows whether it may still write to it.
    """
    with bind_log_context(job_id=job_id):
        run = await _start(engine, job_id)
        if run is None:
            log.info("ingestion job %s is not waiting; nothing to do", job_id)
            return None
        with bind_log_context(book_id=run.book_id):
            return await _run_and_record(
                engine, run, read_pdf, embedder, batch_size, page_reader, copy
            )


async def _run_and_record(
    engine: AsyncEngine,
    run: Run,
    read_pdf: ReadPdf,
    embedder: Embedder,
    batch_size: int,
    page_reader: PageReader | None,
    copy: CopyBook | None,
) -> float | None:
    try:
        with _tracer.span("ingest.job", job_id=str(run.job_id), attempts=run.attempts):
            await _run(engine, run, read_pdf, embedder, batch_size, page_reader, copy)
        return None
    except Exception as exc:
        # Also when the reader deletes the book, and its job and chunks go with it (#537): whichever
        # write or read comes next fails, which stops the work, and the write below finds no job.
        message = f"{type(exc).__name__}: {exc}"
        wait = None
        values: dict[str, object] = {
            "status": "failed",
            "error": message[:_MAX_ERROR_CHARS],
            "finished_at": _now(),
        }
        if is_transient(exc) and run.attempts < MAX_ATTEMPTS:
            wait = RETRY_WAIT_BASE**run.attempts
            values = queued_again(f"retrying after {message}")
        try:
            await _update_job(engine, run, **values)
        except RunEndedElsewhere:
            log.info(
                "ingestion job %s stopped: its book was deleted or it was given up", run.job_id
            )
            return None
        if wait is None:
            log.error("ingestion job %s failed", run.job_id, exc_info=exc)
        else:
            log.warning("ingestion job %s: transient error, will retry: %s", run.job_id, message)
        return wait
