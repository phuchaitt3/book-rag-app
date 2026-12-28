"""The memory of its own that a job process needs to copy one book to Qdrant (#561). Linux only.

The worker's main process loads the code and then forks its job processes, which share its memory
until they write to it. This program does the same with the worker's own code; the figure is what
the child alone holds (`Private_*`), before, during and after the copy.

Run: python job_copy.py <book id>   with DATABASE_URL, REDIS_URL and QDRANT_URL set
"""

from __future__ import annotations

import json
import sys
import uuid
from pathlib import Path

import billiard  # Celery's version of multiprocessing, which starts its job processes
from sqlalchemy import text

from book_rag_worker.config import WorkerSettings
from book_rag_worker.worker import Worker, build_worker

POLL_S = 0.01


def private_bytes(pid: int) -> int:
    lines = Path(f"/proc/{pid}/smaps_rollup").read_text().splitlines()
    return sum(int(line.split()[1]) for line in lines if line.startswith("Private_")) * 1024


def child(pipe, worker: Worker, book: uuid.UUID) -> None:
    process = worker._open()

    async def connect() -> None:
        async with process.engine.connect() as conn:
            await conn.execute(text("SELECT 1"))

    process.loop.run(connect())
    pipe.send("connected")
    pipe.recv()
    process.loop.run(worker._copy(process.engine, book))
    pipe.send("copied")
    pipe.recv()


def main(book: uuid.UUID) -> None:
    # No page reader: its program is not installed here, and the copy does not use it.
    worker = build_worker(WorkerSettings(vector_store="qdrant", page_reader="none"))
    ctx = billiard.get_context("fork")
    mine, theirs = ctx.Pipe()
    process = ctx.Process(target=child, args=(theirs, worker, book))
    process.start()
    theirs.close()
    mine.recv()  # EOFError when the child died
    before = highest = private_bytes(process.pid)
    mine.send("go")
    while not mine.poll(POLL_S):
        highest = max(highest, private_bytes(process.pid))
    mine.recv()
    after = private_bytes(process.pid)
    mine.send("end")
    process.join()
    figures = {"before": before, "highest": max(highest, after), "after": after}
    print(json.dumps({f"{k}_mib": round(v / 2**20, 1) for k, v in figures.items()}))


if __name__ == "__main__":
    main(uuid.UUID(sys.argv[1]))
