"""Bring the queue in Redis back in line with the job rows in Postgres (ADR 0019, #502, #503).

Every worker runs this from time to time, one of them at once. It is the only repair, whatever
went wrong: a killed worker, a killed job process, a lost message, or a Redis that was away.

- A waiting (`queued`) job without a message is sent again.
- A `running` job without a lease has lost its worker: back to `queued`, or `failed` after
  MAX_ATTEMPTS starts, so that a book that kills its worker does not take down one after another.
- A `running` job with a lease but no progress for `stuck_after` is failed.

The first two act only on what looks wrong in two passes in a row: a message may be on its way,
and after a pause of the whole machine every lease has expired until its run renews it.
"""

import asyncio
import json
import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from redis.asyncio import Redis
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from book_rag_api.jobs import JOB_ID_HEADER, QUEUE_NAME
from book_rag_api.models import IngestionJob
from book_rag_worker.ingest import MAX_ATTEMPTS, queued_again
from book_rag_worker.lease import holds, lease_key

log = logging.getLogger(__name__)

TURN_KEY = "ingestion:repair:turn"
SUSPECTS_KEY = "ingestion:repair:suspects"


@dataclass(frozen=True, slots=True)
class JobState:
    id: uuid.UUID
    book_id: uuid.UUID
    status: str
    attempts: int
    started_at: datetime | None
    progress_at: datetime | None

    @property
    def mark(self) -> str:
        """Names this state of the job: a job that has moved on since is a new suspect."""
        return f"{self.id} {self.status} {self.attempts} {self.started_at} "


async def _waiting_messages(redis: Redis) -> set[str]:
    """Job ids of the messages in the queue."""
    messages = await redis.lrange(QUEUE_NAME, 0, -1)
    return {str(json.loads(message)["headers"].get(JOB_ID_HEADER)) for message in messages}


async def _unfinished(engine: AsyncEngine) -> list[JobState]:
    async with AsyncSession(engine) as session:
        rows = await session.execute(
            select(
                IngestionJob.id,
                IngestionJob.book_id,
                IngestionJob.status,
                IngestionJob.attempts,
                IngestionJob.started_at,
                IngestionJob.progress_at,
            )
            .where(IngestionJob.status.in_(("queued", "running")))
            .order_by(IngestionJob.created_at)
        )
        return [JobState(*row) for row in rows.tuples()]


async def _change(engine: AsyncEngine, job: JobState, values: dict[str, object]) -> bool:
    """Write to a running job, unless it has moved on since it was read."""
    async with AsyncSession(engine) as session:
        result = await session.execute(
            update(IngestionJob)
            .where(
                IngestionJob.id == job.id,
                IngestionJob.status == "running",
                IngestionJob.started_at.is_not_distinct_from(job.started_at),
            )
            .values(**values)
        )
        await session.commit()
        return bool(result.rowcount)  # type: ignore[attr-defined]


def _failed(error: str) -> dict[str, object]:
    return {"status": "failed", "error": error, "finished_at": datetime.now(UTC)}


async def _return_lost_run(engine: AsyncEngine, job: JobState) -> bool:
    """True when the job is waiting again and needs a message."""
    if job.attempts >= MAX_ATTEMPTS:
        error = f"the worker was killed; not run again after {job.attempts} starts"
        if await _change(engine, job, _failed(error)):
            log.error("ingestion job %s lost its worker too often; failed", job.id)
        return False
    if not await _change(engine, job, queued_again("the worker was killed; will run again")):
        return False
    log.warning("ingestion job %s lost its worker; returned to the queue", job.id)
    return True


def _last_progress(job: JobState) -> datetime | None:
    return max((t for t in (job.started_at, job.progress_at) if t is not None), default=None)


async def repair(
    engine: AsyncEngine, redis: Redis, *, interval: float, stuck_after: timedelta
) -> list[uuid.UUID]:
    """One pass. Returns the jobs whose message must be sent; the caller sends them."""
    # Not deleted at the end: the passes of all workers together stay `interval` apart.
    if not await redis.set(TURN_KEY, "1", nx=True, px=int(interval * 900)):
        return []
    jobs = await _unfinished(engine)
    sent = await _waiting_messages(redis) if any(j.status == "queued" for j in jobs) else set()
    running = [job for job in jobs if job.status == "running"]
    keys = [lease_key(job.book_id) for job in running]
    holders = (
        dict(zip((j.id for j in running), await redis.mget(keys), strict=True)) if keys else {}
    )
    raw = await redis.get(SUSPECTS_KEY)
    before = set(json.loads(raw)) if raw else set()

    suspects: list[str] = []
    to_send: list[uuid.UUID] = []
    for job in jobs:
        if job.status == "running" and holds(holders[job.id], job.id):
            last = _last_progress(job)
            stuck = last is not None and last < datetime.now(UTC) - stuck_after
            error = f"stuck: no progress for over {stuck_after}"
            if stuck and await _change(engine, job, _failed(error)):
                log.error("ingestion job %s is stuck; failed", job.id)
            continue
        if job.status == "queued" and str(job.id) in sent:
            continue
        if job.mark not in before:
            suspects.append(job.mark)
        elif job.status == "queued" or await _return_lost_run(engine, job):
            to_send.append(job.id)
    await redis.set(SUSPECTS_KEY, json.dumps(suspects), px=int(interval * 3000))
    return to_send


async def repair_within(
    engine: AsyncEngine, redis: Redis, *, interval: float, stuck_after: timedelta, limit: float
) -> list[uuid.UUID]:
    async with asyncio.timeout(limit):
        return await repair(engine, redis, interval=interval, stuck_after=stuck_after)
