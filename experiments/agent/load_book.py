"""Put the book into the database of compose.yaml with the app's own ingestion, and print its id.

  uv run python experiments/agent/load_book.py <folder that holds the PDF> <file name>

No app image is built: the migrations and the ingestion run on the host. Vectors stay in Postgres.
"""

import asyncio
import os
import subprocess
import sys
import time
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from book_rag.providers import OllamaEmbedder
from book_rag_api.auth import DEV_OWNER
from book_rag_api.models import EMBEDDING_DIM, Book, Chunk, IngestionJob
from book_rag_worker.ingest import run_ingestion
from book_rag_worker.storage import LocalStorage

ROOT = Path(__file__).resolve().parents[2]
DATABASE_URL = "postgresql+asyncpg://bookrag:bookrag@127.0.0.1:55350/bookrag"
OLLAMA_URL = "http://127.0.0.1:55351"


async def load(folder: Path, name: str) -> None:
    engine = create_async_engine(DATABASE_URL)
    async with AsyncSession(engine, expire_on_commit=False) as session:
        book = Book(owner_id=DEV_OWNER, title="Việt Nam sử lược, Quyển I", storage_key=name)
        session.add(book)
        await session.flush()
        job = IngestionJob(book_id=book.id)
        session.add(job)
        await session.commit()
    embedder = OllamaEmbedder("bge-m3", EMBEDDING_DIM, OLLAMA_URL)
    start = time.perf_counter()
    await run_ingestion(engine, job.id, LocalStorage(folder).read, embedder, batch_size=8)
    async with AsyncSession(engine) as session:
        done = await session.get_one(IngestionJob, job.id)
        chunks = await session.scalar(select(func.count()).where(Chunk.book_id == book.id))
    await engine.dispose()
    print(f"{done.status} {done.error or ''}: {chunks} chunks, {time.perf_counter() - start:.0f} s")
    print(f"BOOK_ID={book.id}")


if __name__ == "__main__":
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=ROOT / "apps" / "api",
        env={**os.environ, "DATABASE_URL": DATABASE_URL},
        check=True,
    )
    asyncio.run(load(Path(sys.argv[1]), sys.argv[2]))
