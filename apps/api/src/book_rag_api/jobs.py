"""Ingestion jobs: enqueue a book for the worker, and read a job's progress.

The row in `ingestion_jobs` is the truth and the message in Redis only a hint to look at it, so a
lost or doubled message does no harm: the worker's repair loop sends the message of a waiting row
again, and a run starts only when its row is waiting (ADR 0019).
"""

import asyncio
import logging
import uuid
from datetime import datetime
from typing import Annotated

from celery import Celery
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from book_rag_api.auth import Owner
from book_rag_api.models import Book, Chunk, IngestionJob

log = logging.getLogger(__name__)

# The task the worker registers under this name; the API sends it without importing the worker.
INGEST_TASK = "ingest_book"
# The Redis list that holds the waiting messages. The repair loop reads it.
QUEUE_NAME = "ingestion"
# Message header with the job id, so that the repair loop need not decode the message body.
JOB_ID_HEADER = "ingestion_job_id"

# How long an upload may wait for Redis before it is accepted without a message.
SEND_LIMIT_S = 2.0
# The same for one answer of Redis. The libraries try several times, which the limit above cuts off.
_SOCKET_TIMEOUT_S = 0.5

# First half of the lock key for one user's uploads. Any fixed number does, as long as no other
# two-part lock in this database uses it (Postgres keeps these apart from one-part locks).
UPLOAD_LOCK_KEY = 550


def create_queue(redis_url: str, *, socket_timeout: float = _SOCKET_TIMEOUT_S) -> Celery:
    """The Celery app, used by the API to send jobs and by the worker to take them."""
    queue = Celery("book-rag", broker=redis_url, set_as_current=False)
    queue.conf.update(
        task_default_queue=QUEUE_NAME,
        task_ignore_result=True,  # the job row holds the result
        # A message is removed when its run ends, not when it starts, so a worker that is told to
        # stop puts it back, and a worker holds no message beyond the ones it is working on.
        task_acks_late=True,
        worker_prefetch_multiplier=1,
        broker_connection_retry_on_startup=True,
        broker_transport_options={
            "socket_connect_timeout": socket_timeout,
            "socket_timeout": socket_timeout,
        },
    )
    return queue


def send_ingestion(queue: Celery, job_id: uuid.UUID, *, countdown: float | None = None) -> None:
    """Put the message for `job_id` in the queue. Blocks, and raises when Redis is away."""
    queue.send_task(
        INGEST_TASK,
        args=[str(job_id)],
        headers={JOB_ID_HEADER: str(job_id)},
        countdown=countdown,
        retry=False,
    )


async def lock_uploads(session: AsyncSession, owner: str) -> None:
    """Let one upload of `owner` at a time pass, over all API copies, until the session's
    transaction ends. Users whose ids share a hash wait for each other, which is harmless."""
    await session.execute(
        text("SELECT pg_advisory_xact_lock(CAST(:key AS int), hashtext(:owner))"),
        {"key": UPLOAD_LOCK_KEY, "owner": owner},
    )


async def count_unfinished_books(session: AsyncSession, owner: str) -> int:
    """Books of `owner` that wait for a worker or are in work."""
    return (
        await session.scalar(
            select(func.count(IngestionJob.book_id.distinct()))
            .join(Book, Book.id == IngestionJob.book_id)
            .where(Book.owner_id == owner, IngestionJob.status.in_(("queued", "running")))
        )
        or 0
    )


async def hand_to_worker(queue: Celery | None, job_id: uuid.UUID) -> None:
    """Send the message of a committed job. Never raises: when Redis is away (or `queue` is None)
    the job waits until a worker's repair loop finds it, so the upload is accepted all the same.
    A send that is cut off may still arrive later, which does no harm."""
    if queue is None:
        return
    try:
        async with asyncio.timeout(SEND_LIMIT_S):
            await asyncio.to_thread(send_ingestion, queue, job_id)
    except Exception as error:  # whatever the reason, the row is committed: do not fail here
        log.warning("job %s has no message yet, a worker will find it: %r", job_id, error)


async def enqueue_ingestion(
    engine: AsyncEngine, queue: Celery | None, book_id: uuid.UUID
) -> uuid.UUID:
    """Record a waiting job for a book that is already stored and hand it to the worker. Does not
    look at the limit on unfinished books."""
    async with AsyncSession(engine) as session:
        job = IngestionJob(book_id=book_id)
        session.add(job)
        await session.flush()
        job_id = job.id
        await session.commit()
    await hand_to_worker(queue, job_id)
    return job_id


class IngestionProgress(BaseModel):
    id: uuid.UUID
    book_id: uuid.UUID
    status: str
    stage: str | None
    error: str | None
    pages_flagged: int
    pages_read: int
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    chunks_total: int
    chunks_embedded: int


router = APIRouter(tags=["ingestion"])


def _engine(request: Request) -> AsyncEngine:
    engine: AsyncEngine = request.app.state.engine
    return engine


@router.get("/ingestion-jobs/{job_id}")
async def get_ingestion_job(
    job_id: uuid.UUID, owner: Owner, engine: Annotated[AsyncEngine, Depends(_engine)]
) -> IngestionProgress:
    """Status, current stage and, while embedding, how many chunks are done. A job of another
    owner's book is 404, the same as a missing job."""
    async with AsyncSession(engine) as session:
        job = await session.scalar(
            select(IngestionJob)
            .join(Book, Book.id == IngestionJob.book_id)
            .where(IngestionJob.id == job_id, Book.owner_id == owner)
        )
        if job is None:
            raise HTTPException(status_code=404, detail="ingestion job not found")
        total, embedded = (
            await session.execute(
                select(func.count(), func.count(Chunk.embedding)).where(
                    Chunk.book_id == job.book_id
                )
            )
        ).one()
    return IngestionProgress(
        id=job.id,
        book_id=job.book_id,
        status=job.status,
        stage=job.stage,
        error=job.error,
        pages_flagged=job.pages_flagged,
        pages_read=job.pages_read,
        created_at=job.created_at,
        started_at=job.started_at,
        finished_at=job.finished_at,
        chunks_total=total,
        chunks_embedded=embedded,
    )
