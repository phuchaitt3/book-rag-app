"""Find books whose vectors in Qdrant differ from Postgres, and put them right (ADR 0020).

An upload copies its own vectors. This is for what no job sees: a Qdrant that lost its disk, or a
delete that did not reach it. A worker starts it every few minutes, as a process of its own:
`repair` is cut off after seconds, and in the upload queue it could wait behind a long book.

By hand, `python -m book_rag_worker.vector_check --full` compares the ids of every book. That also
finds a book with the right number of vectors but the wrong ones, and it fills a new Qdrant.
"""

import argparse
import asyncio
import logging
import random
import sys
import time
from dataclasses import dataclass
from uuid import UUID

from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncEngine

from book_rag_api.db import create_engine
from book_rag_api.models import Book, Chunk, IngestionJob
from book_rag_api.observability import configure_logging
from book_rag_api.vector_checks import CheckRecord, save_check
from book_rag_api.vector_index import VectorIndex
from book_rag_worker.config import WorkerSettings, get_worker_settings
from book_rag_worker.ingest import is_transient
from book_rag_worker.lease import Lease, take
from book_rag_worker.vector_copy import copy_book, read_rows

log = logging.getLogger(__name__)

TURN_KEY = "vectors:check:turn"
LEASE_KEY = "vectors:check:lease"
LEASE_SECONDS = 40.0
LEASE_RENEW = 10.0
REDIS_TIMEOUT = 10.0
# So many books in a row that fail with an outage mean that a store is away, not that they are bad.
AWAY_AFTER = 3


@dataclass(frozen=True, slots=True)
class Result:
    repaired: int  # books that differed and now do not
    out_of_step: int  # books that could not be put right


async def _books(engine: AsyncEngine) -> dict[UUID, int | None]:
    """The number of chunks of every book, or None while it is not finished: its upload copies the
    vectors itself. Finished means what it means to the chat: the latest job succeeded, or there
    is none."""
    latest = (
        select(IngestionJob.book_id, IngestionJob.status)
        .ext(distinct_on(IngestionJob.book_id))
        .order_by(IngestionJob.book_id, IngestionJob.created_at.desc())
        .subquery()
    )
    counted = select(Chunk.book_id, func.count().label("chunks")).group_by(Chunk.book_id).subquery()
    rows = await read_rows(
        engine,
        select(Book.id, latest.c.status, func.coalesce(counted.c.chunks, 0).label("chunks"))
        .outerjoin(latest, latest.c.book_id == Book.id)
        .outerjoin(counted, counted.c.book_id == Book.id),
    )
    return {row.id: row.chunks if row.status in (None, "succeeded") else None for row in rows}


async def check(engine: AsyncEngine, index: VectorIndex, *, full: bool = False) -> Result:
    """One pass over all books. Raises when a store is away, because then it knows nothing.

    The counts only say where to look: `copy_book` compares ids. So it does no harm that uploads
    and deletes go on meanwhile and a count is out of date.
    """
    await index.ensure()
    there = await index.counts()
    books = await _books(engine)  # after Qdrant: a book that is missing here is gone for good
    todo = list(there.keys() - books.keys())
    for book_id, chunks in books.items():
        if chunks is not None and (full or chunks != there.get(book_id, 0)):
            todo.append(book_id)
    random.shuffle(todo)  # so that bad books next to each other do not end every pass at one place

    repaired = out_of_step = failed_in_a_row = 0
    for book_id in todo:
        try:
            if book_id in books:
                changed = await copy_book(engine, index, book_id)
            else:
                await index.delete_book(book_id)
                changed = there[book_id]
        except Exception as error:  # one bad book must not keep the others from being checked
            out_of_step += 1
            transient = is_transient(error)
            log.warning(
                "could not check the vectors of book %s: %r",
                book_id,
                error,
                exc_info=not transient,
            )
            failed_in_a_row = failed_in_a_row + 1 if transient else 0
            if failed_in_a_row == AWAY_AFTER:
                raise
        else:
            repaired += changed > 0
            failed_in_a_row = 0
    return Result(repaired, out_of_step)


async def _check_and_save(
    engine: AsyncEngine, redis: Redis, index: VectorIndex, lease: Lease, *, full: bool
) -> Result | None:
    """None when another check has taken the lease meanwhile."""
    started = time.monotonic()
    work = asyncio.create_task(check(engine, index, full=full))
    keep = asyncio.create_task(lease.keep())
    try:
        await asyncio.wait({work, keep}, return_when=asyncio.FIRST_COMPLETED)
        if not work.done():
            return None
        result = work.result()
        await save_check(redis, CheckRecord(time.time(), result.out_of_step))
    finally:
        work.cancel()
        keep.cancel()
        await asyncio.wait({work, keep})
        await lease.release()
    log.log(
        logging.WARNING if result.repaired or result.out_of_step else logging.INFO,
        "vectors checked in %.1f s: %s books put right, %s still out of step",
        time.monotonic() - started,
        result.repaired,
        result.out_of_step,
    )
    return result


async def run(settings: WorkerSettings, *, every: float | None = None, full: bool = False) -> int:
    """Returns the exit code: 0 when all books are in step, or when it was not our turn.

    With `every`, the passes of all workers together stay about that many seconds apart.
    """
    engine = create_engine(settings.database_url, pool_size=1, max_overflow=0)
    redis = Redis.from_url(
        settings.redis_url, socket_timeout=REDIS_TIMEOUT, socket_connect_timeout=REDIS_TIMEOUT
    )
    index = VectorIndex(settings.qdrant_url, keywords=settings.keyword_store == "qdrant")
    try:
        if every is not None and not await redis.set(TURN_KEY, "1", nx=True, px=int(every * 900)):
            return 0
        lease = await take(redis, LEASE_KEY, "check", seconds=LEASE_SECONDS, renew=LEASE_RENEW)
        if lease is None:
            log.warning("another check of the vectors is running; this one did nothing")
            return 0 if every is not None else 1
        result = await _check_and_save(engine, redis, index, lease, full=full)
        if result is None:
            log.warning("another check of the vectors took over; this one stopped")
            return 1
        return 1 if result.out_of_step else 0
    except Exception as error:
        # Without a record, so the alert on the age of the last check sees it.
        away = is_transient(error) or isinstance(error, RedisError)
        log.error("the check of the vectors did not finish: %r", error, exc_info=not away)
        return 1
    finally:
        await index.aclose()
        await redis.aclose()
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m book_rag_worker.vector_check")
    parser.add_argument("--full", action="store_true", help="compare the ids of every book")
    parser.add_argument(
        "--every",
        type=float,
        metavar="SECONDS",
        help="do nothing if a check started less than about this long ago (for the worker)",
    )
    args = parser.parse_args()
    configure_logging(level=logging.INFO)
    sys.exit(asyncio.run(run(get_worker_settings(), every=args.every, full=args.full)))


if __name__ == "__main__":
    main()
