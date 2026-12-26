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

from book_rag_api.models import EMBEDDING_DIM
from book_rag_api.observability import configure_logging
from book_rag_worker.config import WorkerSettings
from book_rag_worker.worker import Timing, build_worker

EMBEDDING = "embedding in process"
READING = "reading in process"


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


def main() -> int:
    options = Options(**json.loads(sys.argv[1]))
    configure_logging(level=logging.INFO)

    def read_pdf(key: str) -> bytes:
        print(READING, os.getpid(), flush=True)
        time.sleep(options.read_seconds)
        return (Path(options.storage) / key).read_bytes()

    worker = build_worker(
        WorkerSettings(
            database_url=options.database_url,
            redis_url=options.redis_url,
            embed_batch_size=2,
            page_reader="none",
            worker_concurrency=options.concurrency,
            shutdown_timeout=options.grace,
            otel_exporter_otlp_endpoint=options.traces,
        ),
        embedder=SlowEmbedder(options.embed_seconds, options.failures),
        read_pdf=read_pdf,
        timing=Timing(
            lease=3.0, renew=0.5, repair_interval=options.repair_interval, repair_limit=5.0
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
