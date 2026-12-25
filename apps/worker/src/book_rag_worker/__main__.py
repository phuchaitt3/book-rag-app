"""`python -m book_rag_worker init|run`."""

import asyncio
import logging
import signal
import sys
from collections.abc import Callable
from typing import Any

from sqlalchemy import text

from book_rag_api.observability import configure_logging
from book_rag_api.tracing import OtelTracer, build_tracing, instrument_engine
from book_rag_worker import ingest
from book_rag_worker.config import get_worker_settings
from book_rag_worker.recovery import recover_forever
from book_rag_worker.worker import Worker, build_worker

log = logging.getLogger(__name__)


# Any fixed number does, as long as nothing else in this database locks on it.
INIT_LOCK_KEY = 468_001


async def init_schema(worker: Worker) -> None:
    """Create the queue tables unless they exist (Procrastinate's schema is not idempotent).

    Workers that start together take turns: without the lock, all of them see no tables, all
    create them, and all but one fail (#468). The lock belongs to a transaction, so it is
    released even if this process dies, and it works through a transaction-mode pooler.
    """
    try:
        async with worker.engine.begin() as conn:
            await conn.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": INIT_LOCK_KEY})
            async with worker.app.open_async():
                rows = await worker.app.connector.execute_query_all_async(
                    "SELECT to_regclass('public.procrastinate_jobs') AS t"
                )
                if rows[0]["t"] is None:
                    await worker.app.schema_manager.apply_schema_async()
    finally:
        await worker.engine.dispose()  # `init` exits next; an open pool would outlive its loop


def stop_on_signals(stop: asyncio.Event) -> Callable[[], None]:
    """Set `stop` on SIGTERM and SIGINT; returns a function that undoes it.

    Windows has no loop signal handlers, so there `signal.signal` is used (SIGTERM is not
    delivered there; Ctrl+C is). Tests set the event themselves and never send a signal.
    """
    loop = asyncio.get_running_loop()
    signals = [signal.SIGINT, signal.SIGTERM]
    installed: list[signal.Signals] = []
    previous: dict[signal.Signals, Any] = {}
    for sig in signals:
        try:
            loop.add_signal_handler(sig, stop.set)
            installed.append(sig)
        except (NotImplementedError, RuntimeError):
            previous[sig] = signal.signal(sig, lambda *_: loop.call_soon_threadsafe(stop.set))

    def undo() -> None:
        for sig in installed:
            loop.remove_signal_handler(sig)
        for sig, handler in previous.items():
            signal.signal(sig, handler)

    return undo


async def run(worker: Worker, stop: asyncio.Event | None = None) -> None:
    """Work until `stop` is set (SIGTERM or SIGINT set it when `stop` is not given).

    Stopping takes no new job and gives the running ones `worker.shutdown_timeout` seconds; one
    still running then is cancelled and returned to the queue (see `ingest`), so it is runnable
    again. Then the pools are closed and `run` returns, so the process exits 0. Meanwhile the
    jobs of killed workers are returned to the queue (see `recovery`).
    """
    own_stop = stop is None
    if stop is None:
        stop = asyncio.Event()
    undo = stop_on_signals(stop) if own_stop else None
    try:
        async with worker.app.open_async():
            queue = asyncio.create_task(
                worker.app.run_worker_async(
                    concurrency=worker.concurrency,
                    install_signal_handlers=False,
                    shutdown_graceful_timeout=worker.shutdown_timeout,
                    update_heartbeat_interval=worker.heartbeat_interval,
                    stalled_worker_timeout=worker.dead_after,
                )
            )
            recovery = asyncio.create_task(recover_forever(worker))
            stopper = asyncio.create_task(stop.wait())
            try:
                await asyncio.wait({queue, stopper}, return_when=asyncio.FIRST_COMPLETED)
                if not queue.done():
                    log.info("stop requested; finishing or releasing the running jobs")
                    queue.cancel()  # the queue's own graceful path: stop, wait, abort
                try:
                    await queue
                except asyncio.CancelledError:
                    if not stop.is_set():
                        raise
            finally:
                stopper.cancel()
                recovery.cancel()
                await asyncio.wait({recovery})  # it uses the pools that are closed next
    finally:
        if undo is not None:
            undo()
        await worker.engine.dispose()


def main() -> None:
    configure_logging(level=logging.INFO)
    if sys.platform == "win32":  # psycopg's async mode needs a selector loop
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    command = sys.argv[1] if len(sys.argv) > 1 else "run"
    settings = get_worker_settings()
    provider = build_tracing(settings.otel_exporter_otlp_endpoint, service_name="book-rag-worker")
    if provider is not None:
        ingest.set_tracer(OtelTracer.from_provider(provider))
    worker = build_worker(settings)
    if provider is not None:
        instrument_engine(worker.engine, provider)
    if command == "init":
        asyncio.run(init_schema(worker))
    elif command == "run":
        try:
            asyncio.run(run(worker))
        finally:
            if provider is not None:
                provider.shutdown()  # flushes spans still queued for the collector
    else:
        sys.exit("usage: python -m book_rag_worker [init|run]")


if __name__ == "__main__":
    main()
