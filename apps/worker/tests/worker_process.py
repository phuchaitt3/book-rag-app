"""A worker process that test_worker_process.py starts, stops and kills.

Usage: `python worker_process.py <options as JSON>` (`Options` below). It works like the real one,
with a fake embedder and short intervals, and prints one line for each embedding request.
"""

import asyncio
import json
import logging
import os
import sys
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from book_rag_api import rate_limit
from book_rag_api.models import EMBEDDING_DIM
from book_rag_api.observability import configure_logging
from book_rag_api.vector_index import VectorIndex
from book_rag_worker import vector_copy
from book_rag_worker.config import WorkerSettings
from book_rag_worker.worker import Timing, build_worker

EMBEDDING = "embedding in process"
READING = "reading in process"
COPYING = "copying in process"


@dataclass
class Options:
    database_url: str
    redis_url: str
    storage: str
    embed_seconds: float = 0.0  # per request; the test book has three
    read_seconds: float = 0.0  # reading the file, in a thread that nothing can interrupt
    concurrency: int = 1
    grace: float = 20.0
    redelivery: float | None = None  # seconds after which Celery delivers a message again
    failures: int = 0  # embedding requests that fail with a connection error before one works
    repair_interval: float = 1.0
    traces: str | None = None  # the address spans are sent to
    qdrant: str | None = None  # its address; None: Postgres is the vector store
    check_interval: float = 300.0  # between two checks of the vectors in Qdrant
    copy_seconds: float = 0.0  # after each vector written to Qdrant, then written one by one


class SlowEmbedder:
    dimension = EMBEDDING_DIM

    def __init__(self, seconds: float, failures: int) -> None:
        self.seconds = seconds
        self.failures = failures  # each job process counts its own

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        print(EMBEDDING, os.getpid(), flush=True)
        await asyncio.sleep(self.seconds)
        if self.failures > 0:
            self.failures -= 1
            raise ConnectionError("the embedder is away")
        return [[0.0] * EMBEDDING_DIM for _ in texts]


def slow_down_the_copy(seconds: float) -> None:
    write = VectorIndex.upsert

    async def write_slowly(
        self: VectorIndex,
        book_id: UUID,
        ids: Sequence[UUID],
        vectors: Sequence[Sequence[float]],
        words: Sequence[str] | None = None,
    ) -> None:
        await write(self, book_id, ids, vectors, words)
        print(COPYING, os.getpid(), flush=True)
        await asyncio.sleep(seconds)

    vector_copy.BATCH = 1
    VectorIndex.upsert = write_slowly  # type: ignore[method-assign]


def main() -> int:
    options = Options(**json.loads(sys.argv[1]))
    configure_logging(level=logging.INFO)

    def read_pdf(key: str) -> bytes:
        print(READING, os.getpid(), flush=True)
        time.sleep(options.read_seconds)
        return (Path(options.storage) / key).read_bytes()

    # The app gives up on Redis after 0.25 s, and a job then waits for the repair loop. On a busy
    # test machine a healthy Redis can be slower than that. Shorter than the lease below (#616).
    rate_limit.REDIS_TIMEOUT_S = 2.0
    if options.copy_seconds:
        slow_down_the_copy(options.copy_seconds)
    worker = build_worker(
        WorkerSettings(
            database_url=options.database_url,
            redis_url=options.redis_url,
            embed_batch_size=2,
            page_reader="none",
            worker_concurrency=options.concurrency,
            shutdown_timeout=options.grace,
            otel_exporter_otlp_endpoint=options.traces,
            vector_store="qdrant" if options.qdrant else "postgres",
            qdrant_url=options.qdrant or "",
        ),
        embedder=SlowEmbedder(options.embed_seconds, options.failures),
        read_pdf=read_pdf,
        timing=Timing(
            lease=3.0,
            renew=0.5,
            repair_interval=options.repair_interval,
            repair_limit=5.0,
            check_interval=options.check_interval,
        ),
    )
    if options.redelivery is not None:
        # The last two set how often Celery looks: by default about every 100 seconds.
        worker.app.conf.broker_transport_options = {
            **worker.app.conf.broker_transport_options,
            "visibility_timeout": options.redelivery,
            "unacked_restore_interval": 1,
            "unacked_restore_throttle": 1,
        }
    return worker.start()


if __name__ == "__main__":
    sys.exit(main())
