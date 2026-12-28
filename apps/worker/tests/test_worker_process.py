"""Real worker processes that are stopped and killed, and a Redis that goes away (#502, #503).

Celery's process pool does not exist on Windows, so these run on Linux only.
"""

import asyncio
import json
import os
import signal
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import AsyncIterator, Callable, Iterable, Iterator
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from jobs_in_db import add_book, add_job, assert_same_in_both, chunk_state, job_of
from redis.asyncio import Redis
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncEngine
from testcontainers.community.redis import RedisContainer
from testcontainers.core.container import DockerContainer
from throwaway_db import qdrant_url, redis_url, start_again
from worker_process import COPYING, EMBEDDING, READING, Options

from book_rag_api.jobs import create_queue, enqueue_ingestion
from book_rag_api.models import Book, IngestionJob
from book_rag_api.vector_index import KEYWORD_COLLECTION, VectorIndex
from book_rag_worker.ingest import RETRY_WAIT_BASE

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="Celery has no process pool there")

FOREVER = 600.0


class WorkerProcess:
    def __init__(self, options: Options, log: Path) -> None:
        self._log = log
        with log.open("w") as out:
            self.process = subprocess.Popen(
                [
                    sys.executable,
                    str(Path(__file__).with_name("worker_process.py")),
                    json.dumps(asdict(options)),
                ],
                stdout=out,
                stderr=subprocess.STDOUT,
                start_new_session=True,  # so that a test can kill it with its job processes
            )

    def output(self) -> str:
        return self._log.read_text(errors="replace")

    def job_processes(self, what: str = EMBEDDING) -> list[int]:
        """The processes that have printed `what`, once per time."""
        return [int(x.split()[-1]) for x in self.output().splitlines() if x.startswith(what)]

    def kill(self) -> None:
        """What a crash of the machine or an out-of-memory kill of the container does."""
        if self.process.poll() is None:
            os.killpg(self.process.pid, signal.SIGKILL)
        self.process.wait()

    async def stop(self, limit: float) -> int:
        """What Docker and Kubernetes do. Returns the exit code."""
        self.process.send_signal(signal.SIGTERM)
        return await asyncio.to_thread(self.process.wait, limit)


def checks_of(worker: WorkerProcess) -> list[int]:
    """The processes of this worker that check the vectors, and still run."""
    found = []
    for process in Path("/proc").glob("[0-9]*"):
        try:
            if os.getpgid(int(process.name)) == worker.process.pid and (
                b"book_rag_worker.vector_check" in (process / "cmdline").read_bytes()
            ):
                found.append(int(process.name))
        except OSError:  # it ended meanwhile
            continue
    return found


async def one_check_stays(worker: WorkerProcess, seconds: float, limit: float = 25) -> None:
    """Waits until the same check has run for `seconds`. A check that finds it is not its turn
    ends by itself soon after it starts, so one that is merely seen may be gone a moment later."""
    seen, since = checks_of(worker), time.monotonic()
    async with asyncio.timeout(limit):
        while len(seen) != 1 or time.monotonic() - since < seconds:
            await asyncio.sleep(0.1)
            now = checks_of(worker)
            if now != seen:
                seen, since = now, time.monotonic()


Start = Callable[..., WorkerProcess]


@pytest.fixture
async def start(
    engine: AsyncEngine, redis: Redis, broker: RedisContainer, storage: Path, database_url: str
) -> AsyncIterator[Start]:
    """Starts a worker at each call; all are killed at the end, and their output is printed."""
    async with engine.begin() as conn:  # the tests of the module share one database
        await conn.execute(delete(Book))
    # Asked for now, because a test may stop Redis before it starts a worker.
    base = Options(database_url, redis_url(broker), str(storage))
    workers: list[WorkerProcess] = []

    def start_one(**options: object) -> WorkerProcess:
        worker = WorkerProcess(
            Options(**{**asdict(base), **options}),
            storage / f"worker-{len(workers) + 1}.log",
        )
        workers.append(worker)
        return worker

    yield start_one
    for number, worker in enumerate(workers, start=1):
        worker.kill()
        print(f"--- worker {number}, exit code {worker.process.returncode}\n{worker.output()}")


@pytest.fixture
def send(engine: AsyncEngine, broker: RedisContainer) -> Callable[..., object]:
    """Adds jobs as an upload does: the row, then the message."""
    queue = create_queue(redis_url(broker))

    async def send_jobs(count: int = 1) -> list[uuid.UUID]:
        return [
            await enqueue_ingestion(engine, queue, await add_book(engine)) for _ in range(count)
        ]

    return send_jobs


async def until(condition: Callable[[], object], limit: float = 60) -> None:
    async with asyncio.timeout(limit):
        while not condition():  # noqa: ASYNC110
            await asyncio.sleep(0.1)


async def jobs(engine: AsyncEngine, ids: Iterable[uuid.UUID]) -> list[IngestionJob]:
    return [await job_of(engine, job_id) for job_id in ids]


async def all_succeed(engine: AsyncEngine, ids: list[uuid.UUID], limit: float = 60) -> list[int]:
    """Waits until every job has succeeded with a full set of chunks. Returns their attempts."""
    deadline = time.monotonic() + limit
    while {j.status for j in await jobs(engine, ids)} != {"succeeded"}:
        states = [(j.status, j.attempts, j.error) for j in await jobs(engine, ids)]
        assert time.monotonic() < deadline, states
        assert "failed" not in {status for status, _, _ in states}, states
        await asyncio.sleep(0.2)
    done = await jobs(engine, ids)
    for job in done:
        ordinals, missing = await chunk_state(engine, job.book_id)
        assert ordinals == list(range(len(ordinals))) and ordinals and missing == 0
    return [job.attempts for job in done]


# --- killed -----------------------------------------------------------------------------------


async def test_the_job_of_a_killed_worker_finishes_on_another(
    start: Start, send: Callable[..., object], engine: AsyncEngine
) -> None:
    first = start(embed_seconds=FOREVER)
    [job_id] = await send()  # type: ignore[misc]
    await until(first.job_processes)
    second = start()
    # The job makes no progress, but its worker lives: nobody takes it. Without renewals it would be
    # taken after the lease (3 s) and two repair passes, which are 1 to 2 s apart.
    await asyncio.sleep(10)
    assert (await job_of(engine, job_id)).status == "running"
    assert second.job_processes() == []

    first.kill()
    assert await all_succeed(engine, [job_id]) == [2]


async def test_waiting_jobs_do_not_wait_for_a_killed_worker(
    start: Start, send: Callable[..., object], engine: AsyncEngine
) -> None:
    """In the comparison of #419 the jobs that a killed worker had already taken were stuck."""
    first = start(embed_seconds=FOREVER, concurrency=2)
    ids = await send(8)  # type: ignore[misc]
    await until(lambda: len(set(first.job_processes())) == 2)
    first.kill()
    start(concurrency=2)
    assert sorted(await all_succeed(engine, ids)) == [1] * 6 + [2] * 2


async def test_a_worker_goes_on_after_its_job_process_is_killed(
    start: Start, send: Callable[..., object], engine: AsyncEngine
) -> None:
    worker = start(embed_seconds=2)
    ids = await send(2)  # type: ignore[misc]
    await until(worker.job_processes)
    os.kill(worker.job_processes()[0], signal.SIGKILL)
    assert sorted(await all_succeed(engine, ids)) == [1, 2]
    assert worker.process.poll() is None


async def test_a_worker_killed_while_it_copies_vectors_leaves_nothing_behind(
    start: Start,
    send: Callable[..., object],
    engine: AsyncEngine,
    index: VectorIndex,
    qdrant: DockerContainer,
) -> None:
    first = start(qdrant=qdrant_url(qdrant), copy_seconds=1)
    [job_id] = await send()  # type: ignore[misc]
    await until(lambda: len(first.job_processes(COPYING)) == 2)
    first.kill()
    job = await job_of(engine, job_id)
    assert (job.status, job.stage) == ("running", "copy")
    lost = await index.ids(job.book_id)
    assert len(lost) == 2

    start(qdrant=qdrant_url(qdrant))
    assert await all_succeed(engine, [job_id]) == [2]
    await assert_same_in_both(engine, index, job.book_id)
    assert not lost & await index.ids(job.book_id)


async def test_a_worker_refills_an_emptied_qdrant_and_ends_its_check_when_it_stops(
    start: Start,
    send: Callable[..., object],
    engine: AsyncEngine,
    index: VectorIndex,
    qdrant: DockerContainer,
) -> None:
    worker = start(qdrant=qdrant_url(qdrant), check_interval=2)
    ids = await send(2)  # type: ignore[misc]
    await all_succeed(engine, ids)
    await index._client.delete_collection(KEYWORD_COLLECTION)
    await index.ensure()
    books = [job.book_id for job in await jobs(engine, ids)]
    async with asyncio.timeout(30):
        while not all([await index.count(book) for book in books]):  # noqa: ASYNC110
            await asyncio.sleep(0.2)
    await until(lambda: "2 books put right" in worker.output())
    for book in books:
        await assert_same_in_both(engine, index, book)

    qdrant.get_wrapped_container().pause()  # the next check now waits for its answer
    try:
        await one_check_stays(worker, seconds=3)  # longer than a check without a problem
        assert await worker.stop(limit=15) == 0
        assert checks_of(worker) == []
    finally:
        qdrant.get_wrapped_container().unpause()


# --- a long job -------------------------------------------------------------------------------


async def test_a_job_longer_than_the_redelivery_time_runs_once(
    start: Start, send: Callable[..., object], engine: AsyncEngine
) -> None:
    workers = [start(embed_seconds=4, redelivery=2), start(embed_seconds=4, redelivery=2)]
    [job_id] = await send()  # type: ignore[misc]
    assert await all_succeed(engine, [job_id]) == [1]
    # The message did come again, to the worker without a job, which dropped it.
    assert any("not waiting; dropped" in worker.output() for worker in workers)
    assert sum(len(worker.job_processes()) for worker in workers) == 3


# --- a transient error ------------------------------------------------------------------------


@pytest.mark.parametrize("repair_interval", [600.0, 1.0])
async def test_a_failed_run_starts_again_after_a_wait(
    start: Start, send: Callable[..., object], engine: AsyncEngine, repair_interval: float
) -> None:
    """The delayed message waits inside the worker, not in the queue. Without the repair loop
    (600 s) it brings the second run by itself. With a quick one, the loop misses the message and
    sends another; the two together still make one run."""
    worker = start(failures=1, repair_interval=repair_interval)
    [job_id] = await send()  # type: ignore[misc]
    await until(worker.job_processes)
    failed = datetime.now(UTC)
    assert await all_succeed(engine, [job_id], limit=20) == [2]
    job = await job_of(engine, job_id)
    assert job.started_at is not None
    if repair_interval > 60:
        # Half a second less, because the first run is noticed a moment late.
        assert job.started_at - failed >= timedelta(seconds=RETRY_WAIT_BASE - 0.5)
    else:
        await until(lambda: "not waiting; dropped" in worker.output(), limit=10)
    assert len(worker.job_processes()) == 1 + 3  # the failed request, then the whole book
    assert (await job_of(engine, job_id)).attempts == 2


# --- Redis away -------------------------------------------------------------------------------


async def test_jobs_survive_a_restart_of_redis_during_an_upload(
    start: Start,
    send: Callable[..., object],
    engine: AsyncEngine,
    broker: RedisContainer,
) -> None:
    worker = start(embed_seconds=3)
    ids = await send(2)  # type: ignore[misc]
    await until(worker.job_processes)
    await asyncio.to_thread(broker.get_wrapped_container().stop)
    ids.append(await add_job(engine))  # what an upload leaves when it cannot send the message
    await asyncio.sleep(5)  # longer than the lease
    await asyncio.to_thread(start_again, broker)
    assert await all_succeed(engine, ids) == [1, 1, 1]  # the running one was not disturbed


async def test_jobs_survive_a_redis_that_lost_everything(
    start: Start, send: Callable[..., object], engine: AsyncEngine, redis: Redis
) -> None:
    worker = start(embed_seconds=1)
    ids = await send(4)  # type: ignore[misc]
    await until(worker.job_processes)
    await redis.flushall()
    assert await all_succeed(engine, ids) == [1] * 4


async def test_a_worker_that_starts_before_redis_works_when_it_is_there(
    start: Start, engine: AsyncEngine, broker: RedisContainer
) -> None:
    await asyncio.to_thread(broker.get_wrapped_container().stop)
    worker = start()
    job_id = await add_job(engine)
    await asyncio.sleep(4)
    assert worker.process.poll() is None
    await asyncio.to_thread(start_again, broker)
    assert await all_succeed(engine, [job_id]) == [1]


# --- stopped ----------------------------------------------------------------------------------


async def test_a_stop_returns_every_running_job_and_all_run_again(
    start: Start, send: Callable[..., object], engine: AsyncEngine
) -> None:
    """With several jobs at once, a stop must not lose or fail any of them (#228, #467)."""
    first = start(embed_seconds=FOREVER, concurrency=3, grace=1)
    ids = await send(5)  # type: ignore[misc]
    await until(lambda: len(set(first.job_processes())) == 3)

    assert await first.stop(limit=15) == 0

    stopped = await jobs(engine, ids)
    assert [(j.status, j.attempts) for j in stopped] == [("queued", 0)] * 5  # it does not count
    assert ["shutdown" in (j.error or "") for j in stopped].count(True) == 3
    start(concurrency=3)
    assert await all_succeed(engine, ids) == [1] * 5


async def test_a_stop_lets_a_job_that_finishes_in_time_complete(
    start: Start, send: Callable[..., object], engine: AsyncEngine
) -> None:
    worker = start(embed_seconds=1, grace=10)
    ids = await send(2)  # type: ignore[misc]
    await until(worker.job_processes)
    assert await worker.stop(limit=25) == 0
    assert [j.status for j in await jobs(engine, ids)] == ["succeeded", "queued"]  # no new one


async def test_a_thread_that_cannot_be_interrupted_does_not_hold_up_a_stop(
    start: Start, send: Callable[..., object], engine: AsyncEngine
) -> None:
    worker = start(read_seconds=60, grace=1)
    [job_id] = await send()  # type: ignore[misc]
    await until(lambda: worker.job_processes(READING))
    assert await worker.stop(limit=15) == 0
    assert (await job_of(engine, job_id)).status == "queued"


@pytest.fixture
def collector() -> Iterator[tuple[str, list[bytes]]]:
    """An address that spans can be sent to, and what has arrived there."""
    received: list[bytes] = []

    class Collector(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            received.append(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *_: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Collector)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}", received
    server.shutdown()


@pytest.mark.parametrize("running", [False, True])
async def test_the_spans_of_a_job_process_are_sent_when_it_ends(
    start: Start,
    send: Callable[..., object],
    engine: AsyncEngine,
    collector: tuple[str, list[bytes]],
    monkeypatch: pytest.MonkeyPatch,
    running: bool,
) -> None:
    """Spans are sent in batches, so a stop must send the last ones: of a finished job, and of one
    that the stop cuts off."""
    monkeypatch.setenv("OTEL_BSP_SCHEDULE_DELAY", "600000")  # never by the clock during the test
    address, received = collector
    worker = start(embed_seconds=FOREVER if running else 0, grace=1, traces=address)
    [job_id] = await send()  # type: ignore[misc]
    if running:
        await until(worker.job_processes)
    else:
        await all_succeed(engine, [job_id])
    assert received == []
    assert await worker.stop(limit=15) == 0
    assert b"ingest.job" in b"".join(received)
