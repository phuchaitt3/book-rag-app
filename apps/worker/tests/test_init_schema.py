"""Workers that start together on a database without queue tables all get past `init` (#468).

Needs Docker (testcontainers Postgres). The module's database is migrated but has no queue
tables, so this file must not share it with a test that creates them first.
"""

import asyncio
from pathlib import Path

from sqlalchemy import text

from book_rag_worker.__main__ import init_schema
from book_rag_worker.config import WorkerSettings
from book_rag_worker.worker import build_worker

WORKERS = 4


async def test_workers_starting_together_create_the_queue_tables_once(
    database_url: str, tmp_path: Path
) -> None:
    settings = WorkerSettings(database_url=database_url, storage_dir=tmp_path)
    workers = [build_worker(settings) for _ in range(WORKERS)]
    try:
        results = await asyncio.gather(*(init_schema(w) for w in workers), return_exceptions=True)
        assert results == [None] * WORKERS
        async with workers[0].engine.connect() as conn:
            assert await conn.scalar(text("SELECT count(*) FROM procrastinate_jobs")) == 0
    finally:
        for worker in workers:
            await worker.engine.dispose()
