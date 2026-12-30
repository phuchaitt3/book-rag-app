"""Which change slowed search by meaning in ten books of 2,500 chunks (PREREG-637.md). Kaggle CPU.

Four arms hold the same chunks, one collection each. Every arm is filled once, then searched in two
turns (1 2 3 4, then 4 3 2 1), one Qdrant running at a time, through the app's `VectorIndex.search`
only. Postgres makes the chunks' search words with the app's SQL function and is stopped before the
first fill. Data and books are those of the pgvector scale test, imported and not copied.

Run: python links.py --qdrant-1200 /tmp/q1200/qdrant --qdrant-1210 /tmp/q1210/qdrant
"""

from __future__ import annotations

import asyncio
import json
import os
import random
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

import bench
import compare
import removed_names  # noqa: F401  (before qdrant_arm and screen)
from bench import DIM, book_uuid, chunk_index, chunk_uuid, say
from bench_lib import MID_BOOKS, K, percentile, recall_one
from compare_lib import open_loop, search_paths, split_held
from processors import apart, halves
from qdrant_arm import URL, QdrantIndex, QdrantServer, telemetry
from qdrant_client import AsyncQdrantClient, models
from screen import parser, start

from book_rag_api import vector_index
from book_rag_api.vector_index import BOOK_ID, WORDS, VectorIndex

# arm: (Qdrant version, the words index: None = no words, True = with links, False = without)
ARMS = {
    "1": ("1.20.0", None),
    "2": ("1.21.0", None),
    "3": ("1.21.0", True),
    "4": ("1.21.0", False),
}
TURNS = (("1", "2", "3", "4"), ("4", "3", "2", "1"))
CASES = ("B", "C")
BATCH, AT_ONCE = 500, 8
QPS, WARM_QPS = 5, 20
SEARCH_URL = "http://127.0.0.1:6334"
TICK = os.sysconf("SC_CLK_TCK") if hasattr(os, "sysconf") else 100


def cpu_seconds(pid: int) -> float:
    fields = Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()
    return (int(fields[11]) + int(fields[12])) / TICK


def client() -> AsyncQdrantClient:
    return AsyncQdrantClient(url=URL, prefer_grpc=True, timeout=120, check_compatibility=False)


async def create(index: VectorIndex, words: bool | None) -> None:
    """The arm's empty collection. With links for the words it is the app's own `ensure()`; the
    other two are the same collection without the words, or with their links off."""
    if words:
        await index.ensure()
        return
    c, name = index._client, index._collection
    await c.create_collection(
        name,
        vectors_config=models.VectorParams(size=DIM, distance=models.Distance.COSINE),
        hnsw_config=models.HnswConfigDiff(
            m=vector_index.HNSW_M,
            ef_construct=vector_index.HNSW_EF_CONSTRUCT,
            full_scan_threshold=vector_index.FULL_SCAN_KB,
        ),
    )
    await c.create_payload_index(
        name,
        BOOK_ID,
        field_schema=models.KeywordIndexParams(
            type=models.KeywordIndexType.KEYWORD, is_tenant=True
        ),
        wait=True,
    )
    if words is False:
        await c.create_payload_index(
            name,
            WORDS,
            field_schema=models.TextIndexParams(
                type=models.TextIndexType.TEXT,
                tokenizer=models.TokenizerType.WHITESPACE,
                lowercase=False,
                scoring=models.TextScoringParams(type=models.TextScoringType.BM25),
                enable_hnsw=False,
            ),
            wait=True,
        )


async def upload(index: VectorIndex, corpus: Any, books: list, words: list[str] | None) -> None:
    jobs = iter(
        [(b, s, min(s + BATCH, b.end)) for b in books for s in range(b.start, b.end, BATCH)]
    )

    async def worker() -> None:
        for book, s, e in jobs:
            ids = [chunk_uuid(i) for i in range(s, e)]
            vectors = corpus.vectors[s:e].tolist()
            if words is None:
                await index._client.upsert(
                    index._collection,
                    points=models.Batch(
                        ids=[str(i) for i in ids],
                        vectors=vectors,
                        payloads=[{BOOK_ID: str(book_uuid(book.index))}] * len(ids),
                    ),
                    wait=True,
                )
            else:
                await index.upsert(book_uuid(book.index), ids, vectors, words[s:e])

    async with asyncio.TaskGroup() as group:
        for _ in range(AT_ONCE):
            group.create_task(worker())


async def state(name: str) -> dict:
    """What Qdrant says about the collection once no indexing work is left."""
    c = client()
    try:
        row = await QdrantIndex(c, name, DIM).wait_indexed()
        info = await c.get_collection(name)
    finally:
        await c.close()
    row["payload_schema"] = {k: v.model_dump(mode="json") for k, v in info.payload_schema.items()}
    row["indexed_share"] = round(row["indexed_vectors"] / row["points"], 4)
    return row


async def chunk_words(texts: list[str]) -> list[str]:
    conn = await compare.connect()
    try:
        await conn.execute("CREATE TEMP TABLE texts (i int, text text)")
        await conn.copy_records_to_table("texts", records=list(enumerate(texts)))
        rows = await conn.fetch("SELECT bm25_chunk_words(text) AS w FROM texts ORDER BY i")
    finally:
        await conn.close()
    return [r["w"] or "" for r in rows]


async def searches(index: VectorIndex, specs: list, qps: float) -> tuple[list, list, int]:
    """(times of the finished searches in ms from their planned start, ids per search, errors)."""
    found: list[list] = [[] for _ in specs]

    async def call(i: int) -> bool:
        spec = specs[i]
        try:
            found[i] = await index.search([book_uuid(b) for b in spec.books], spec.qvec.tolist(), K)
        except Exception as exc:  # counted; the block's figures show it
            say("search failed:", repr(exc))
            return False
        return True

    due = [i / qps for i in range(len(specs))]
    times, cut, errors = await open_loop(call, due, due[-1] + 60)
    return times, found, errors + len(cut)


async def block(index: VectorIndex, pid: int, corpus: Any, specs: list) -> tuple[dict, list]:
    paths = search_paths(await asyncio.to_thread(telemetry))
    before, t = cpu_seconds(pid), time.perf_counter()
    await asyncio.sleep(5)
    idle = (cpu_seconds(pid) - before) / (time.perf_counter() - t)
    before, t = cpu_seconds(pid), time.perf_counter()
    times, found, errors = await searches(index, specs, QPS)
    used, wall = cpu_seconds(pid) - before, time.perf_counter() - t
    after = search_paths(await asyncio.to_thread(telemetry))
    recalls = [
        recall_one(
            corpus.vectors,
            bench.ranges_of(corpus, spec.books),
            spec.qvec,
            [chunk_index(u) for u in ids],
        )
        for spec, ids in zip(specs, found, strict=True)
    ]
    count = await index._client.count(
        index._collection,
        count_filter=vector_index._of_books([book_uuid(b) for b in specs[0].books]),
        exact=False,
    )
    row = {
        "searches": len(specs),
        "distinct_queries": len({s.qvec.tobytes() for s in specs}),
        "errors": errors,
        "seconds": round(wall, 1),
        "qdrant_ms_per_search": round(used * 1000 / len(specs), 3),
        "qdrant_idle_cores_before": round(idle, 3),
        "median_ms": round(percentile(times, 0.5), 2),
        "p95_ms": round(percentile(times, 0.95), 2),
        "recall_mean": round(sum(recalls) / len(recalls), 4),
        "recall_min": round(min(recalls), 4),
        "chunks": sum(e - s for s, e in bench.ranges_of(corpus, specs[0].books)),
        "count_estimate": count.count,
        "paths": {k: n - paths.get(k, 0) for k, n in after.items() if n != paths.get(k, 0)},
    }
    return row, times


async def run(st: bench.State) -> None:
    a = st.args
    out = Path(a.out)
    vector_index.EXACT_CHUNKS = a.exact_chunks
    st.results["exact_chunks"] = a.exact_chunks
    binaries = {"1.20.0": a.qdrant_1200, "1.21.0": a.qdrant_1210}
    st.results["qdrant"] = {v: bench.sh(f"{b} --version") for v, b in binaries.items()}
    st.results["versions"] = {p: compare.version(p) for p in ("qdrant-client", "grpcio")}
    senders, stores = halves()
    st.results["processors"] = {"senders": sorted(senders), "stores": sorted(stores)}

    books, corpus, _, _ = compare.load_corpus(st, a.steps)
    n_books = MID_BOOKS + 1 + a.steps
    books = books[:n_books]
    st.results["chunks"] = books[-1].end
    t = time.perf_counter()
    words = await chunk_words(corpus.texts)
    st.results["timings"]["words_s"] = round(time.perf_counter() - t, 1)
    bench.sh("pg_ctlcluster 17 main stop")

    # Queries: a few held-back rows of each book warm up, the rest are halved, one half per turn.
    warm_rows, rest = split_held(corpus.held_by_book, compare.TUNING_PER_BOOK)
    halves_of_rest = [{b: rows[turn::2] for b, rows in rest.items()} for turn in range(len(TURNS))]

    def specs_of(case: str, n: int, held: dict, seed: str) -> list:
        return bench.make_specs(
            case, n, random.Random(seed), replace(corpus, held_by_book=held), n_books
        )

    queries = {
        (turn, case): specs_of(case, a.searches, halves_of_rest[turn], f"{case}-{turn}")
        for turn in range(len(TURNS))
        for case in CASES
    }
    warm = [s for case in CASES for s in specs_of(case, a.warm // 2, warm_rows, f"warm-{case}")]

    def server_of(arm: str) -> QdrantServer:
        root = Path(a.qdrant_root) / f"arm{arm}"
        return QdrantServer(binaries[ARMS[arm][0]], str(root), out / f"qdrant-{a.tag}-{arm}.log")

    res = st.results["arms"] = {}
    for arm, (version, with_links) in ARMS.items():
        server = server_of(arm)
        server.wipe()
        server.start()
        index = VectorIndex(SEARCH_URL)
        try:
            t = time.perf_counter()
            await create(index, with_links)
            await upload(index, corpus, books, None if with_links is None else words)
            upload_s = time.perf_counter() - t
            row = await state(index._collection)
        finally:
            await index.aclose()
            server.stop()
        schema = row["payload_schema"]
        if (WORDS in schema) != (with_links is not None):
            raise RuntimeError(f"arm {arm}: unexpected payload indexes {sorted(schema)}")
        if with_links is False and schema[WORDS]["params"].get("enable_hnsw") is not False:
            raise RuntimeError(f"arm {arm}: the links for words are not off: {schema[WORDS]}")
        res[arm] = {
            "qdrant": version,
            "words_links": with_links,
            "upload_s": round(upload_s, 1),
            "fill_with_index_s": round(time.perf_counter() - t, 1),
            "storage_bytes": compare.folder_bytes(server.storage),
            "filled": row,
            "turns": {},
        }
        say(f"arm {arm} filled:", json.dumps({k: row[k] for k in ("points", "segments")}))
        bench.save(st)

    for turn, order in enumerate(TURNS):
        for arm in order:
            server = server_of(arm)
            restart_s = server.start()
            index = VectorIndex(SEARCH_URL)
            try:
                row = await state(index._collection)
                pid = server.process.pid
                got = res[arm]["turns"][str(turn + 1)] = {
                    "restart_s": restart_s,
                    "segments": row["segments"],
                    "indexed_share": row["indexed_share"],
                    "cases": {},
                }
                with apart(lambda pid=pid: {"qdrant": [pid]}, senders, stores):
                    await searches(index, warm, WARM_QPS)
                    for case in CASES:
                        figures, times = await block(index, pid, corpus, queries[turn, case])
                        got["cases"][case] = figures
                        line = {"arm": arm, "turn": turn + 1, "case": case, "ms": times}
                        with (out / f"latencies-{a.tag}.jsonl").open("a") as f:
                            f.write(json.dumps(line) + "\n")
                        say(f"turn {turn + 1} arm {arm} case {case}:", json.dumps(figures))
                        bench.save(st)
            finally:
                await index.aclose()
                server.stop()


if __name__ == "__main__":
    bench.ALEMBIC_INI = Path(__file__).resolve().parent / "repo" / "apps" / "api" / "alembic.ini"
    p = parser(max_hours=3)
    p.add_argument("--qdrant-1200", required=True)
    p.add_argument("--qdrant-1210", required=True)
    p.add_argument("--qdrant-root", default="/tmp/qdrant-arms")
    p.add_argument("--searches", type=int, default=500)
    p.add_argument("--warm", type=int, default=100)
    p.add_argument("--exact-chunks", type=int, default=vector_index.EXACT_CHUNKS)
    start(p.parse_args(), run)
