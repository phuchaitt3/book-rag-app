"""Qdrant for the comparison (#491): the server process and the search code.

`QdrantIndex` and `QdrantSearcher` start from the adapter that #120 removed from the app
(`git show 3068c41^:apps/api/src/book_rag_api/qdrant_index.py`). Changes: a search effort
(`hnsw_ef`), gRPC (the client's faster transport), no payload in the answers, and the graph values
of the app's Postgres index. Postgres stays the source of truth: a point holds the chunk id, the
vector and the book id.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import signal
import subprocess
import time
import urllib.request
from collections.abc import Sequence
from pathlib import Path
from uuid import UUID

from qdrant_client import AsyncQdrantClient, models
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import defer

from book_rag.retrieval import RetrievedChunk
from book_rag_api.models import Book, Chunk
from book_rag_api.retrieval import SqlChunkSearcher

URL = "http://127.0.0.1:6333"
BOOK_ID = "book_id"
M, EF_CONSTRUCT = 16, 64  # the values of the app's HNSW index (models.py)


class QdrantServer:
    """The Qdrant release binary as a child process, with its files under `root`."""

    def __init__(self, binary: str, root: str, log: Path) -> None:
        self.binary, self.root, self.log = binary, Path(root), log
        self.process: subprocess.Popen | None = None

    @property
    def storage(self) -> Path:
        return self.root / "storage"

    def start(self) -> float:
        """Start and wait until it is ready; returns the seconds that took."""
        self.root.mkdir(parents=True, exist_ok=True)
        env = {
            **os.environ,
            "QDRANT__STORAGE__STORAGE_PATH": str(self.storage),
            "QDRANT__STORAGE__SNAPSHOTS_PATH": str(self.root / "snapshots"),
            "QDRANT__SERVICE__HOST": "127.0.0.1",
            "QDRANT__TELEMETRY_DISABLED": "true",
        }
        t = time.perf_counter()
        with self.log.open("a") as out:
            self.process = subprocess.Popen(
                [self.binary], cwd=self.root, env=env, stdout=out, stderr=subprocess.STDOUT
            )
        while time.perf_counter() - t < 600:
            if self.process.poll() is not None:
                raise RuntimeError(f"Qdrant exited with {self.process.returncode}; see {self.log}")
            try:
                with urllib.request.urlopen(f"{URL}/readyz", timeout=2) as r:
                    if r.status == 200:
                        return round(time.perf_counter() - t, 2)
            except OSError:
                time.sleep(0.1)
        raise RuntimeError("Qdrant was not ready within 600 s")

    def kill(self) -> None:
        """Stop it abruptly, as a crash would."""
        assert self.process is not None
        self.process.send_signal(signal.SIGKILL)
        self.process.wait()
        self.process = None

    def stop(self) -> None:
        if self.process is None:
            return
        self.process.terminate()
        try:
            self.process.wait(timeout=120)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        self.process = None

    def wipe(self) -> None:
        assert self.process is None
        shutil.rmtree(self.root, ignore_errors=True)


def telemetry() -> object:
    with urllib.request.urlopen(f"{URL}/telemetry?details_level=6", timeout=60) as r:
        return json.load(r)


class QdrantIndex:
    def __init__(self, client: AsyncQdrantClient, collection: str, dimension: int) -> None:
        self.client, self.collection, self.dimension = client, collection, dimension
        self.ef: int | None = None
        # A book gets graph links of its own only in a segment that holds this many KB of its
        # vectors; None: Qdrant's default of 10,000 KB, which is 2,500 vectors. 500 KB (125
        # vectors) and no acorn won the trial at the real sizes (PREREG-491.md, item 9).
        self.full_scan_kb: int | None = 500
        self.acorn = False  # also look at neighbours of neighbours when a filter drops many
        self.exact = False  # no graph: compare with every chunk of the books

    async def create(self) -> None:
        await self.client.create_collection(
            self.collection,
            vectors_config=models.VectorParams(
                size=self.dimension, distance=models.Distance.COSINE
            ),
            hnsw_config=models.HnswConfigDiff(
                m=M, ef_construct=EF_CONSTRUCT, full_scan_threshold=self.full_scan_kb
            ),
        )
        # The tenant index keeps the vectors of one book together, so a filtered search touches one
        # book's points.
        await self.client.create_payload_index(
            self.collection,
            BOOK_ID,
            field_schema=models.KeywordIndexParams(
                type=models.KeywordIndexType.KEYWORD, is_tenant=True
            ),
        )

    async def upsert(
        self, books: Sequence[UUID], ids: Sequence[UUID], vectors: Sequence[Sequence[float]]
    ) -> None:
        """Insert or overwrite points, found by the next search. Safe to repeat."""
        await self.client.upsert(
            self.collection,
            points=models.Batch(
                ids=[str(i) for i in ids],
                vectors=[list(v) for v in vectors],
                payloads=[{BOOK_ID: str(b)} for b in books],
            ),
            wait=True,
        )

    async def delete_book(self, book: UUID) -> None:
        await self.client.delete(
            self.collection,
            points_selector=models.FilterSelector(filter=_books_filter([book])),
            wait=True,
        )

    async def wait_indexed(self, max_s: float = 7200, settle_s: float = 2) -> dict:
        """Until Qdrant reports no indexing work left, three readings in a row."""
        t, calm = time.perf_counter(), 0
        while time.perf_counter() - t < max_s:
            info = await self.client.get_collection(self.collection)
            if info.status == models.CollectionStatus.GREY:
                # Work is left but waits for an update since a restart; an empty change starts it.
                await self.client.update_collection(
                    self.collection, optimizers_config=models.OptimizersConfigDiff()
                )
            green = info.status == models.CollectionStatus.GREEN
            calm = calm + 1 if green and info.optimizer_status == "ok" else 0
            if calm == 3:
                return {
                    "points": info.points_count,
                    "indexed_vectors": info.indexed_vectors_count,
                    "segments": info.segments_count,
                    "config": info.config.model_dump(mode="json"),
                }
            await asyncio.sleep(settle_s)
        raise RuntimeError(f"Qdrant was still indexing after {max_s} s")

    async def search(
        self, book_ids: Sequence[UUID] | None, embedding: Sequence[float], limit: int
    ) -> list[UUID]:
        """Chunk ids of the nearest points, best first; `None` searches every book."""
        answer = await self.client.query_points(
            self.collection,
            query=list(embedding),
            query_filter=None if book_ids is None else _books_filter(book_ids),
            search_params=models.SearchParams(
                hnsw_ef=self.ef,
                acorn=models.AcornSearchParams(enable=True) if self.acorn else None,
                exact=self.exact,
            ),
            limit=limit,
            with_payload=False,
        )
        return [UUID(str(p.id)) for p in answer.points]

    async def estimate(self, book_ids: Sequence[UUID]) -> int:
        """About how many chunks these books have, from the index on the book id."""
        answer = await self.client.count(
            self.collection, count_filter=_books_filter(book_ids), exact=False
        )
        return answer.count

    async def all_ids(self) -> set[UUID]:
        out: set[UUID] = set()
        offset = None
        while True:
            points, offset = await self.client.scroll(
                self.collection,
                limit=10_000,
                offset=offset,
                with_payload=False,
                with_vectors=False,
                timeout=120,
            )
            out |= {UUID(str(p.id)) for p in points}
            if offset is None:
                return out


def _books_filter(book_ids: Sequence[UUID]) -> models.Filter:
    return models.Filter(
        must=[
            models.FieldCondition(
                key=BOOK_ID, match=models.MatchAny(any=[str(b) for b in book_ids])
            )
        ]
    )


class QdrantSearcher:
    """Vector search in Qdrant, text and the owner check from Postgres; keyword search unchanged."""

    def __init__(self, index: QdrantIndex, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._index, self._sessions = index, sessions
        self._text = SqlChunkSearcher(sessions)

    async def vector_search(
        self, book_ids: Sequence[UUID], embedding: Sequence[float], limit: int, *, owner_id: str
    ) -> list[RetrievedChunk]:
        ids = await self._index.search(book_ids, embedding, limit)
        if not ids:
            return []
        async with self._sessions() as session:
            # Qdrant holds no owner: Postgres decides which of the points the caller may see. The
            # unused vector stays behind, as in the Postgres arm (app_search.py).
            rows = await session.scalars(
                select(Chunk)
                .join(Book, Book.id == Chunk.book_id)
                .where(Chunk.id.in_(ids), Book.owner_id == owner_id)
                .options(defer(Chunk.embedding))
            )
            found = {
                c.id: RetrievedChunk(
                    id=c.id,
                    text=c.text,
                    page=c.page,
                    section_path=c.section_path,
                    book_id=c.book_id,
                )
                for c in rows
            }
        # Qdrant's order is the ranking; a point whose chunk is gone from Postgres is skipped.
        return [found[i] for i in ids if i in found]

    async def text_search(
        self, book_ids: Sequence[UUID], query: str, limit: int, *, owner_id: str
    ) -> list[RetrievedChunk]:
        return await self._text.text_search(book_ids, query, limit, owner_id=owner_id)
