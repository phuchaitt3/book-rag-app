"""The programs that send the searches in the rate steps of the Qdrant comparison (#491).

One Python process runs out of its processor core at 40 to 60 searches a second, before either
store does, so several processes share a step: process `w` of `n` sends searches w, w + n, ...
Each keeps the clock of the whole step, so a late process shows up in the times. Each has one
processor of its own, apart from those of the stores.
"""

from __future__ import annotations

import asyncio
import contextlib
import multiprocessing
import time
import uuid
from typing import Any

import bench
from compare_lib import open_loop
from processors import pin_self

START_DELAY_S = 0.5  # time to hand every process its searches before the first is due
CONNECTIONS = 90  # of all senders together, as many as the scale test's single driver may open


def make_engine(pool_size: int, max_overflow: int):
    """The engine settings of the pgvector scale test."""
    from sqlalchemy.ext.asyncio import create_async_engine

    return create_async_engine(
        bench.ASYNC_DSN,
        pool_size=pool_size,
        max_overflow=max_overflow,
        pool_pre_ping=True,
        connect_args={
            "statement_cache_size": 0,
            "prepared_statement_name_func": lambda: f"__asyncpg_{uuid.uuid4()}__",
        },
    )


async def open_all(engine, n: int) -> None:
    """Open `n` connections now, so that no rate step pays for it."""
    for connection in await asyncio.gather(*(engine.connect() for _ in range(n))):
        await connection.close()  # back to the pool, still open


async def _serve(
    pipe,
    arm: str,
    ef: int | None,
    collection: str,
    pool: tuple[int, int],
    tune: dict[str, list[str]] | None,
) -> None:
    from app_search import LightSearcher
    from sqlalchemy.ext.asyncio import async_sessionmaker

    engine = make_engine(*pool)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    await open_all(engine, pool[0])
    client = index = None
    if tune is not None:
        from tuned_search import CandidateSearcher  # of the index-settings test (#521)

        searcher: Any = CandidateSearcher(sessions, **tune)
    elif arm == "postgres":
        searcher = LightSearcher(sessions)
    elif arm.startswith("app"):  # the search that ships (#561); keywords in Qdrant too (#618)
        from book_rag_api.retrieval import QdrantChunkSearcher
        from book_rag_api.vector_index import VectorIndex

        keywords = arm == "app-qdrant"
        index = VectorIndex("http://127.0.0.1:6334", collection or None, keywords=keywords)
        searcher = QdrantChunkSearcher(sessions, index)
    else:
        from qdrant_arm import URL, QdrantIndex, QdrantSearcher
        from qdrant_client import AsyncQdrantClient

        client = AsyncQdrantClient(url=URL, prefer_grpc=True, timeout=120)
        old = QdrantIndex(client, collection, bench.DIM)
        old.ef = ef
        searcher = QdrantSearcher(old, sessions)
    try:
        while (job := await asyncio.to_thread(pipe.recv)) is not None:
            specs, due, start, limit_s = job

            async def call(i: int, specs: list = specs) -> bool:
                got = await bench.hybrid_call(searcher, specs[i])
                return got["vec"][0] is not None and got["kw"][0] is not None

            await asyncio.sleep(max(0.0, start - time.perf_counter()))
            cpu, t = time.process_time(), time.perf_counter()
            done, cut, errors = await open_loop(call, due, limit_s, start)
            share = (time.process_time() - cpu) / (time.perf_counter() - t)
            pipe.send((done, cut, errors, share))
    finally:
        if client is not None:
            await client.close()
        if index is not None:
            await index.aclose()
        await engine.dispose()


def _main(cpu: int, *args) -> None:
    pin_self({cpu})
    asyncio.run(_serve(*args))


class Drivers:
    """One process per processor in `cpus`; together they send one rate step. Linux only: they
    share one clock."""

    def __init__(
        self,
        cpus: set[int],
        arm: str,
        ef: int | None,
        collection: str,
        overflow: int,
        tune: dict[str, list[str]] | None = None,
    ) -> None:
        """`overflow`: how many of the connections are opened on demand and closed after use.
        `tune`: the Postgres settings of a candidate of #521, instead of the app's own."""
        ctx = multiprocessing.get_context("spawn")
        self.pipes, self.processes = [], []
        n = len(cpus)
        pool = ((CONNECTIONS - overflow) // n, overflow // n)
        for cpu in sorted(cpus):
            mine, theirs = ctx.Pipe()
            process = ctx.Process(
                target=_main,
                args=(cpu, theirs, arm, ef, collection, pool, tune),
                daemon=True,
            )
            process.start()
            theirs.close()
            self.pipes.append(mine)
            self.processes.append(process)

    async def step(self, specs: list, qps: float, limit_s: float) -> tuple[list, list, int, list]:
        """(times of the finished searches, ages of the cut ones, errors, core share of each)."""
        n, start = len(self.pipes), time.perf_counter() + START_DELAY_S
        due = [i / qps for i in range(len(specs))]
        for w, pipe in enumerate(self.pipes):
            pipe.send((specs[w::n], due[w::n], start, limit_s))
        parts = await asyncio.gather(*(asyncio.to_thread(pipe.recv) for pipe in self.pipes))
        return (
            [x for p in parts for x in p[0]],
            [x for p in parts for x in p[1]],
            sum(p[2] for p in parts),
            [round(p[3], 3) for p in parts],
        )

    def close(self) -> None:
        for pipe, process in zip(self.pipes, self.processes, strict=True):
            with contextlib.suppress(OSError):  # it already ended
                pipe.send(None)
            process.join(timeout=30)
            if process.is_alive():
                process.terminate()
