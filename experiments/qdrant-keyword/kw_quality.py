"""Limit 6 of PREREG-618.md: does the app find the right passage as often with keyword search in
Qdrant as with keyword search in Postgres?

The 208 blind questions on the PDF version of the book, with 24 other books in the library, through
the app's own retriever (vector search in Qdrant for both, RRF, the reranker off and on). Scope
`one` (only the right book chosen) is judged; `ten` (nine others chosen too) is reported.

DATA_DIR holds pdf.jsonl and other_books.jsonl (bm25-options/quality_corpus.py) and others.npy
(bm25-options/quality.py embed). Needs Docker (Postgres and Qdrant, removed afterwards), Ollama with
bge-m3 for the question vectors (saved to DATA_DIR/questions.npy once) and the reranker server.

  uv run --with scipy python experiments/qdrant-keyword/kw_quality.py [--limit N]
"""

# ruff: noqa: E402
from __future__ import annotations

import argparse
import asyncio
import json
import os
import platform
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "bm25-options"), str(HERE.parents[1] / "infra" / "db")]
import numpy as np
import quality as old  # also puts experiments/e2e on the path
from alembic import command
from alembic.config import Config
from quality_corpus import SEARCHED
from sqlalchemy import insert, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from testcontainers.core.container import DockerContainer
from testcontainers.core.waiting_utils import wait_for_logs
from throwaway_db import postgres

from book_rag.providers.tei import TeiReranker
from book_rag.retrieval.hybrid import HybridRetriever
from book_rag_api.models import Book, Chunk
from book_rag_api.retrieval import QdrantChunkSearcher
from book_rag_api.vector_index import KEYWORD_COLLECTION, VectorIndex
from book_rag_worker.vector_copy import copy_book

QDRANT_IMAGE = (
    "qdrant/qdrant:v1.21.0@sha256:2cbc4543e574deb7df55e41eea0acfe577765ed5c3eebd850e9b6000466aeb23"
)
TOP_K = 5


class Saved:
    """The embedder of the retriever: the question vectors computed once."""

    def __init__(self, vectors: dict[str, list[float]]) -> None:
        self.vectors = vectors

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return [self.vectors[t] for t in texts]


class Fallbacks:
    """A reranker that fails is silent in the app. Here it voids the run."""

    def __init__(self) -> None:
        self.reasons: list[str] = []

    def stage_done(self, *args: object) -> None: ...

    def retrieval_done(self, *args: object) -> None: ...

    def rerank_fallback(self, reason: str) -> None:
        self.reasons.append(reason)


def question_vectors(data: Path, queries: list[str]) -> np.ndarray:
    path = data / "questions.npy"
    if not path.is_file():
        np.save(path, np.asarray(old.gap.ollama_embed(queries), dtype=np.float32))
    vectors = old.unit(np.load(path))
    assert len(vectors) == len(queries)
    return vectors


async def add_book(engine: Any, title: str, chunks: list[str], vectors: np.ndarray) -> list[UUID]:
    book, ids = uuid4(), [uuid4() for _ in chunks]
    async with engine.begin() as conn:
        await conn.execute(insert(Book).values(id=book, title=title, owner_id="o"))
        await conn.execute(
            insert(Chunk),
            [
                {"id": i, "book_id": book, "ordinal": o, "text": t, "embedding": v.tolist()}
                for o, (i, t, v) in enumerate(zip(ids, chunks, vectors, strict=True))
            ],
        )
    return [book, *ids]


async def run(url: str, qdrant: str, data: Path, reranker_url: str, limit: int | None) -> dict:
    rows = [r for r in old.read(old.gap.QUESTIONS) if r["kind"] == "blind"]
    assert len(rows) == 208
    qv = question_vectors(data, [r["question"] for r in rows])
    embedder = Saved({r["question"]: v.tolist() for r, v in zip(rows, qv, strict=True)})
    rows = rows[:limit]
    pdf = old.read(data / "pdf.jsonl")
    others = old.read(data / "other_books.jsonl")
    others_v = old.unit(np.load(data / "others.npy"))

    engine = create_async_engine(url)
    index = VectorIndex(qdrant, keywords=True)
    plain = VectorIndex(qdrant, KEYWORD_COLLECTION)  # same points; keywords stay in Postgres
    try:
        await index.ensure()
        added, start = [], 0
        for k, b in enumerate(others):
            n = len(b["chunks"])
            if k < SEARCHED:
                vectors, start = others_v[start : start + n], start + n
            else:
                # Only the first nine are ever chosen. The others are there for the word
                # statistics, and a point needs a vector: a random one that no search sees.
                vectors = old.unit(np.random.default_rng(k).normal(size=(n, others_v.shape[1])))
            added.append(await add_book(engine, b["title"], b["chunks"], vectors))
        assert start == len(others_v)
        texts = [r["text"] for r in pdf]
        book, *ids = await add_book(
            engine, "P", texts, old.unit([json.loads(r["emb"]) for r in pdf])
        )
        for b in [book, *(a[0] for a in added)]:
            await copy_book(engine, index, b)
        async with engine.begin() as conn:
            await conn.execute(text("ANALYZE"))
        gold = [
            {
                ids[i]
                for i, t in enumerate(map(old.gap.norm, texts))
                if old.gap.norm(r["evidence"]) in t
            }
            for r in rows
        ]
        assert all(gold), "a question has no passage with its evidence"

        sessions = async_sessionmaker(engine)
        searchers = {
            "postgres": QdrantChunkSearcher(sessions, plain),
            "qdrant": QdrantChunkSearcher(sessions, index),
        }
        scopes = {"one": [book], "ten": [book, *(a[0] for a in added[:SEARCHED])]}
        out: dict[str, Any] = {"questions": len(rows), "library_books": len(others) + 1}
        for scope, books in scopes.items():
            for reranked in (False, True):
                name = f"{scope}, {'with' if reranked else 'without'} reranker"
                res: dict[str, Any] = {}
                hits: dict[str, np.ndarray] = {}
                keywords: dict[str, list[list[UUID]]] = {}
                for store, searcher in searchers.items():
                    seen = Fallbacks()
                    retriever = HybridRetriever(
                        searcher,
                        embedder,
                        TeiReranker(reranker_url, timeout=120) if reranked else None,
                        observer=seen,
                    )
                    ranked, legs = [], []
                    for r in rows:
                        found = await retriever.retrieve(
                            books, r["question"], owner_id="o", top_k=TOP_K
                        )
                        ranked.append([c.id for c in found])
                        if not reranked:
                            leg = await searcher.text_search(books, r["question"], 30, owner_id="o")
                            legs.append([c.id for c in leg])
                    if seen.reasons:
                        raise RuntimeError(f"the reranker failed {len(seen.reasons)} times")
                    res[store], hits[store] = old.score(gold, ranked)
                    if not reranked:
                        res[f"{store}, keywords alone"], _ = old.score(gold, legs)
                        keywords[store] = legs
                res["qdrant - postgres"] = old.compare(hits["postgres"], hits["qdrant"])
                if keywords:
                    res["top-30 keyword overlap"] = round(
                        float(np.mean([
                            len(set(a) & set(b)) / max(len(a), len(b), 1)
                            for a, b in zip(keywords["postgres"], keywords["qdrant"], strict=True)
                        ])), 2,
                    )  # fmt: skip
                out[name] = res
                print(name, json.dumps(res), flush=True)
        return out
    finally:
        await index.aclose()
        await plain.aclose()
        await engine.dispose()


def hardware() -> dict[str, str]:
    gpu = subprocess.run(
        ["nvidia-smi", "--query-gpu=name,clocks.max.gr,power.limit", "--format=csv,noheader"],
        capture_output=True,
        text=True,
    )
    return {
        "machine": "laptop" if platform.node() == "DESKTOP-AJVJ9LP" else "other",
        "processor": platform.processor(),
        "gpu": gpu.stdout.strip(),
        "laptop_mode": os.environ.get("LAPTOP_MODE", "not recorded"),
    }


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--limit", type=int)
    p.add_argument("--reranker-url", default="http://127.0.0.1:8080")
    a = p.parse_args()
    data = Path(os.environ["DATA_DIR"])
    qdrant = DockerContainer(QDRANT_IMAGE).with_exposed_ports(6334).with_name("qdrant618-quality")
    with postgres().with_name("pg618-quality") as pg, qdrant:
        wait_for_logs(qdrant, "gRPC listening", timeout=60)
        url = pg.get_connection_url()
        cfg = Config(str(old.fts_accent_sql.ALEMBIC_INI))
        cfg.set_main_option("sqlalchemy.url", url)
        command.upgrade(cfg, "head")
        address = f"http://{qdrant.get_container_host_ip()}:{qdrant.get_exposed_port(6334)}"
        report = asyncio.run(run(url, address, data, a.reranker_url, a.limit))
    report["hardware"] = hardware()
    out = HERE / "results" / ("quality-smoke.json" if a.limit else "quality.json")
    out.write_text(json.dumps(report, indent=1), encoding="utf-8")
    print("wrote", out)


if __name__ == "__main__":
    main()
