"""Return the jobs of a killed worker to the queue (#503).

A worker that is killed (out of memory, power loss) leaves its jobs marked as running, and the
queue never hands them out again. Every worker therefore looks for such jobs from time to time.
This is a loop beside the queue and not a periodic job in it: a periodic job would wait behind
the books already queued, and behind the one this worker is busy with.
"""

import asyncio
import logging
import uuid

import procrastinate
from procrastinate.jobs import Status
from sqlalchemy import text

from book_rag_api.jobs import INGEST_TASK
from book_rag_worker.ingest import MAX_RETRIES, close_dead_run
from book_rag_worker.worker import Worker

log = logging.getLogger(__name__)

# Any fixed number does, as long as nothing else in this database locks on it.
RECOVERY_LOCK_KEY = 503_001

Run = tuple[int | None, int]  # queue job id and its attempt number: one run of one job


async def recover_jobs(worker: Worker, suspects: set[Run]) -> set[Run]:
    """Recover the runs that look dead now and are in `suspects`; return all that look dead now.

    Pass the result to the next call. A run must look dead twice in a row, because after a pause
    of the whole machine (sleep, a frozen VM) every worker looks dead until its next heartbeat.
    """
    async with worker.engine.begin() as conn:
        # One worker at a time: with a list read before another worker's recovery, this one could
        # take a job away from the worker that has just picked it up.
        await conn.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": RECOVERY_LOCK_KEY})
        stalled = await worker.app.job_manager.get_stalled_jobs(
            task_name=INGEST_TASK, seconds_since_heartbeat=worker.dead_after
        )
        seen: set[Run] = set()
        for job in stalled:
            run = (job.id, job.attempts)
            seen.add(run)
            if run in suspects:
                try:
                    await _recover(worker, job)
                except Exception:  # one job must not keep the others from being recovered
                    log.exception("could not recover queue job %s", job.id)
    return seen


async def _recover(worker: Worker, job: procrastinate.jobs.Job) -> None:
    manager = worker.app.job_manager
    job_id = uuid.UUID(str(job.task_kwargs["job_id"]))
    # A book that kills its worker each time must not take down one worker after another.
    run_again = job.attempts < MAX_RETRIES
    if not await close_dead_run(worker.engine, job_id, run_again=run_again):
        # Killed after its last write, or the book was deleted: nothing is left to do.
        await manager.finish_job(job, Status.SUCCEEDED, delete_job=False)
    elif run_again:
        log.warning("ingestion job %s lost its worker; returned to the queue", job_id)
        await manager.retry_job(job)
    else:
        log.error("ingestion job %s lost its worker too often; failed", job_id)
        await manager.finish_job(job, Status.FAILED, delete_job=False)


async def recover_forever(worker: Worker) -> None:
    """Check every `worker.recovery_interval` seconds until cancelled."""
    suspects: set[Run] = set()
    while True:
        try:
            suspects = await recover_jobs(worker, suspects)
        except Exception:  # for example the database is briefly away; the next check tries again
            log.exception("looking for jobs of killed workers failed")
            suspects = set()
        await asyncio.sleep(worker.recovery_interval)
