"""A worker process that test_killed_worker.py kills.

Usage: `python worker_to_kill.py <database url> <storage folder>`. It embeds one batch of its
first job, prints its process ID and then hangs in the next batch.
"""

import asyncio
import os
import sys
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path

from book_rag_api.models import EMBEDDING_DIM
from book_rag_worker.__main__ import run
from book_rag_worker.config import WorkerSettings
from book_rag_worker.worker import Worker, build_worker

BATCH = 2


def quick(worker: Worker) -> Worker:
    """The same worker with a short life sign, so that a dead one is noticed within seconds."""
    return replace(worker, heartbeat_interval=0.5, dead_after=3.0, recovery_interval=1.0)


class HangingEmbedder:
    dimension = EMBEDDING_DIM

    def __init__(self) -> None:
        self.calls = 0

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        self.calls += 1
        if self.calls > 1:
            print(os.getpid(), flush=True)
            await asyncio.Event().wait()
        return [[0.0] * EMBEDDING_DIM for _ in texts]


if __name__ == "__main__":
    if sys.platform == "win32":  # psycopg's async mode needs a selector loop
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    settings = WorkerSettings(
        database_url=sys.argv[1], storage_dir=Path(sys.argv[2]), embed_batch_size=BATCH
    )
    asyncio.run(run(quick(build_worker(settings, embedder=HangingEmbedder()))))
