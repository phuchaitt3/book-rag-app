"""Criterion 5 of ADR 0012: does design 4 find the right passage as often as today's search? (#423)

The 208 blind questions on the PDF and the HTML version of the book, as in
`experiments/e2e/fts_accent_sql.py`, but with 24 other real books in the index. Each keyword leg is
fused (RRF) with the same vector leg (exact cosine), as the app does. Two scopes:

  one   only the right book is searched: criterion 5 is judged here
  ten   the right book and nine others are searched: reported beside it. Today's search ranks each
        book alone and interleaves the lists by rank (`SqlChunkSearcher.text_search`).

A hit is a top-5 chunk of the right book that contains the evidence sentence. The published
90.4 (PDF) and 89.9 (HTML) predate #430, which fixed k1 and b in today's query (they were cut to
1 and 0); `--before-430` repeats that setting, to check the harness against them.

DATA_DIR holds `pdf.jsonl` (ordinal, text, emb: the PDF's 392 chunks with their stored vectors) and
`other_books.jsonl` (quality_corpus.py). HTML_CHUNKS and QUESTION_VECTORS name the saved files.

  uv run --with scipy python experiments/bm25-options/quality.py embed   (needs Ollama, bge-m3)
  uv run --with scipy python experiments/bm25-options/quality.py run [--limit N] [--before-430]
  uv run --with scipy python experiments/bm25-options/quality.py app [--limit N]

`app` (#461) compares the old search (schema 0008) with the app's own searcher (newest schema) on
the same rows of the app's database image, once with only the right book in the library and once
with the 24 others too.
"""

# ruff: noqa: E402
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

os.environ.setdefault("BOOK_ID", "unused")
os.environ.setdefault("DUMP_DIR", "unused")
HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / "e2e"), str(HERE.parents[1] / "infra" / "db")]
import designs
import fts_accent_sql
import gap
import numpy as np
from old_search import SCHEMA
from quality_corpus import SEARCHED
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncConnection,
    AsyncEngine,
    async_sessionmaker,
    create_async_engine,
)

from book_rag_api.retrieval import SqlChunkSearcher

DATA = Path(os.environ["DATA_DIR"])
IMAGE = (
    "timescale/timescaledb-ha@sha256:"
    "0ab10d51606c6193b6bf4eb877f492b3083ba850aaa0e65c80a6f347b653c6ed"
)
PUBLISHED = {"P": 90.4, "H": 89.9}
WORKERS = 4
N = gap.CANDIDATES


def read(path: Path) -> list[dict[str, Any]]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x]


def unit(v: Any) -> np.ndarray:
    a = np.asarray(v, dtype=np.float32)
    return a / np.linalg.norm(a, axis=1, keepdims=True)


def embed() -> None:
    others = [t for b in read(DATA / "other_books.jsonl")[:SEARCHED] for t in b["chunks"]]
    html = [r["text"] for r in read(gap.HTML_CHUNKS)]
    np.save(DATA / "others.npy", np.asarray(gap.ollama_embed(others), dtype=np.float32))
    np.save(DATA / "html.npy", np.asarray(gap.ollama_embed(html), dtype=np.float32))
    pdf = read(DATA / "pdf.jsonl")[:32]
    again = unit(gap.ollama_embed([r["text"] for r in pdf]))
    same = (again * unit([json.loads(r["emb"]) for r in pdf])).sum(1)
    print(
        f"{len(others)} + {len(html)} chunks; min cosine with stored PDF vectors {same.min():.5f}"
    )


async def add_book(conn: AsyncConnection, title: str, chunks: list[str]) -> list[UUID]:
    book, ids = uuid4(), [uuid4() for _ in chunks]
    await conn.execute(
        text("INSERT INTO books (id, title, owner_id) VALUES (:i, :t, 'o')"),
        {"i": book, "t": title},
    )
    await conn.execute(
        text("INSERT INTO chunks (id, book_id, ordinal, text) VALUES (:i, :b, :o, :t)"),
        [
            {"i": i, "b": book, "o": o, "t": t}
            for o, (i, t) in enumerate(zip(ids, chunks, strict=True))
        ],
    )
    return [book, *ids]


async def today(conn: AsyncConnection, books: list[UUID], query: str) -> list[UUID]:
    per_book = []
    for b in books:
        params = {
            "book_id": b, "owner_id": "o", "query": query, "share": designs.RARE_SHARE,
            "k1": designs.K1, "b": designs.B, "limit": N,
        }  # fmt: skip
        per_book.append([r.id for r in await conn.execute(designs.BM25_SEARCH, params)])
    return [ids[rank] for rank in range(N) for ids in per_book if rank < len(ids)][:N]


async def design4(conn: AsyncConnection, books: list[UUID], query: str) -> list[UUID]:
    params = {"book_ids": books, "owner_id": "o", "query": query, "limit": N}
    return [r.id for r in await conn.execute(designs.pgts_search(len(books)), params)]


async def leg(engine: AsyncEngine, search: Any, books: list[UUID], queries: list[str]) -> list[Any]:
    out: list[Any] = [None] * len(queries)

    async def worker(k: int) -> None:
        async with engine.connect() as conn:
            for i in range(k, len(queries), WORKERS):
                out[i] = await search(conn, books, queries[i])

    await asyncio.gather(*(worker(k) for k in range(WORKERS)))
    return out


def compare(base: np.ndarray, new: np.ndarray) -> dict[str, Any]:
    """Design 4 minus today's, in points, with a paired bootstrap interval over questions."""
    d = new.astype(float) - base
    pick = np.random.default_rng(423).integers(0, len(d), (10_000, len(d)))
    low, high = np.percentile(d[pick].mean(1) * 100, [2.5, 97.5])
    return {
        "diff": round(d.mean() * 100, 1), "ci95": [round(low, 1), round(high, 1)],
        "gained": np.flatnonzero(d > 0).tolist(), "lost": np.flatnonzero(d < 0).tolist(),
    }  # fmt: skip


def score(gold: list[set[UUID]], ranked: list[list[UUID]]) -> tuple[dict[str, float], np.ndarray]:
    pairs = list(zip(gold, ranked, strict=True))
    hits = np.array([bool(g & set(r[:5])) for g, r in pairs])
    first = np.mean([bool(g & set(r[:1])) for g, r in pairs])
    return {"hit@5": round(hits.mean() * 100, 1), "hit@1": round(first * 100, 1)}, hits


async def run(url: str, limit: int | None, before_430: bool) -> dict[str, Any]:
    rows = [r for r in read(gap.QUESTIONS) if r["kind"] == "blind"]
    qv = unit(np.load(os.environ["QUESTION_VECTORS"]))
    assert len(rows) == len(qv) == 208
    rows, qv = rows[:limit], qv[:limit]
    queries = [r["question"] for r in rows]
    others = read(DATA / "other_books.jsonl")
    pdf = read(DATA / "pdf.jsonl")
    right = {
        "P": ([r["text"] for r in pdf], unit([json.loads(r["emb"]) for r in pdf])),
        "H": ([r["text"] for r in read(gap.HTML_CHUNKS)], unit(np.load(DATA / "html.npy"))),
    }
    others_v = unit(np.load(DATA / "others.npy"))
    engine = create_async_engine(url, connect_args={"server_settings": designs.PGTS_SETTINGS})
    report: dict[str, Any] = {"questions": len(rows), "library_books": len(others) + 1}
    async with engine.begin() as conn:
        added = [await add_book(conn, b["title"], b["chunks"]) for b in others]
    ddl = designs.PGTS_DDL
    async with engine.begin() as conn:
        for s in ddl[:-2]:
            await conn.execute(text(s))
    for name, (texts, vectors) in right.items():
        async with engine.begin() as conn:
            book, *ids = await add_book(conn, name, texts)
            for s in [*fts_accent_sql.STATS["tsv_bi"], *ddl[-2:], "ANALYZE"]:
                await conn.execute(text(s))
        gold = [
            {ids[i] for i, t in enumerate(map(gap.norm, texts)) if gap.norm(r["evidence"]) in t}
            for r in rows
        ]
        assert all(gold), "a question has no passage with its evidence"
        searched = added[:SEARCHED]
        scopes = {
            "one": ([book], ids, vectors),
            "ten": (
                [book, *(a[0] for a in searched)],
                [*ids, *(i for a in searched for i in a[1:])],
                np.concatenate([vectors, others_v]),
            ),
        }
        out: dict[str, Any] = {"chunks": len(texts)}
        if before_430:
            del scopes["ten"]
        for scope, (books, all_ids, v) in scopes.items():
            assert len(all_ids) == len(v)
            dense = [[all_ids[i] for i in r] for r in gap.top_n(qv @ v.T + 1.0, N)]
            res: dict[str, Any] = {}
            hits: dict[str, np.ndarray] = {}
            legs: dict[str, list[list[UUID]]] = {}

            res["vector only"], _ = score(gold, dense)
            for label, search in (("today", today), ("design 4", design4)):
                t0 = time.perf_counter()
                legs[label] = await leg(engine, search, books, queries)
                res[f"{label} seconds"] = round(time.perf_counter() - t0, 1)
                res[f"{label} alone"], hits[f"{label} alone"] = score(gold, legs[label])
                fused = [gap.rrf([d, k]) for d, k in zip(dense, legs[label], strict=True)]
                res[label], hits[label] = score(gold, fused)
            res["top-30 overlap"] = round(
                float(np.mean([
                    len(set(a) & set(b)) / max(len(a), len(b), 1)
                    for a, b in zip(legs["today"], legs["design 4"], strict=True)
                ])), 2,
            )  # fmt: skip
            res["design 4 - today"] = compare(hits["today"], hits["design 4"])
            res["design 4 - today, alone"] = compare(hits["today alone"], hits["design 4 alone"])
            out[scope] = res
            print(name, scope, json.dumps(res), flush=True)
        if limit is None:
            out["reproduces published"] = bool(out["one"]["today"]["hit@5"] == PUBLISHED[name])
        report[name] = out
        async with engine.begin() as conn:  # the other version of the book must not stay indexed
            await conn.execute(text(f"DROP INDEX {designs.BM25_INDEX}"))
            await conn.execute(text("DELETE FROM books WHERE id = :b"), {"b": book})
            left = await conn.scalar(
                text("SELECT count(*) FROM chunks WHERE book_id = :b"), {"b": book}
            )
            assert left == 0
    await engine.dispose()
    return report


async def app_leg(url: str, books: list[UUID], queries: list[str]) -> list[list[UUID]]:
    engine = create_async_engine(url)
    searcher = SqlChunkSearcher(async_sessionmaker(engine))
    gate = asyncio.Semaphore(WORKERS)

    async def one(query: str) -> list[UUID]:
        async with gate:
            return [c.id for c in await searcher.text_search(books, query, N, owner_id="o")]

    out = await asyncio.gather(*(one(q) for q in queries))
    await engine.dispose()
    return out


async def run_app(url: str, cfg: Any, limit: int | None) -> dict[str, Any]:
    from alembic import command

    rows = [r for r in read(gap.QUESTIONS) if r["kind"] == "blind"]
    qv = unit(np.load(os.environ["QUESTION_VECTORS"]))
    assert len(rows) == len(qv) == 208
    rows, qv = rows[:limit], qv[:limit]
    queries = [r["question"] for r in rows]
    pdf = read(DATA / "pdf.jsonl")
    right = {
        "P": ([r["text"] for r in pdf], unit([json.loads(r["emb"]) for r in pdf])),
        "H": ([r["text"] for r in read(gap.HTML_CHUNKS)], unit(np.load(DATA / "html.npy"))),
    }
    others_v = unit(np.load(DATA / "others.npy"))
    report: dict[str, Any] = {"questions": len(rows)}
    added: list[list[UUID]] = []
    for library in ("alone", "with 24 others"):
        if library != "alone":
            engine = create_async_engine(url)
            async with engine.begin() as conn:
                others = read(DATA / "other_books.jsonl")
                added = [await add_book(conn, b["title"], b["chunks"]) for b in others]
            await engine.dispose()
        for name, (texts, vectors) in right.items():
            # A new engine per schema: a pooled connection keeps statements of the old columns.
            engine = create_async_engine(url)
            async with engine.begin() as conn:
                book, *ids = await add_book(conn, name, texts)
                for s in [*fts_accent_sql.STATS["tsv_bi"], "ANALYZE"]:
                    await conn.execute(text(s))
            gold = [
                {ids[i] for i, t in enumerate(map(gap.norm, texts)) if gap.norm(r["evidence"]) in t}
                for r in rows
            ]
            assert all(gold), "a question has no passage with its evidence"
            scopes = {"one": ([book], ids, vectors)}
            if added:
                searched = added[:SEARCHED]
                scopes["ten"] = (
                    [book, *(a[0] for a in searched)],
                    [*ids, *(i for a in searched for i in a[1:])],
                    np.concatenate([vectors, others_v]),
                )
            old = {k: await leg(engine, today, v[0], queries) for k, v in scopes.items()}
            await engine.dispose()
            await asyncio.to_thread(command.upgrade, cfg, "head")
            new = {k: await app_leg(url, v[0], queries) for k, v in scopes.items()}
            await asyncio.to_thread(command.downgrade, cfg, SCHEMA)
            for scope, (_, all_ids, v) in scopes.items():
                assert len(all_ids) == len(v)
                dense = [[all_ids[i] for i in r] for r in gap.top_n(qv @ v.T + 1.0, N)]
                res: dict[str, Any] = {}
                hits: dict[str, np.ndarray] = {}
                for label, keyword in (("old", old[scope]), ("app", new[scope])):
                    res[f"{label} alone"], _ = score(gold, keyword)
                    fused = [gap.rrf([d, k]) for d, k in zip(dense, keyword, strict=True)]
                    res[label], hits[label] = score(gold, fused)
                res["app - old"] = compare(hits["old"], hits["app"])
                report[f"{name}, library {library}, {scope}"] = res
                print(f"{name}, library {library}, {scope}", json.dumps(res), flush=True)
            engine = create_async_engine(url)
            async with engine.begin() as conn:
                await conn.execute(text("DELETE FROM books WHERE id = :b"), {"b": book})
            await engine.dispose()
    return report


def app_main(limit: int | None) -> None:
    from alembic import command
    from alembic.config import Config
    from throwaway_db import postgres

    with postgres().with_name("pgts461-quality") as pg:
        url = pg.get_connection_url()
        cfg = Config(str(fts_accent_sql.ALEMBIC_INI))
        cfg.set_main_option("sqlalchemy.url", url)
        command.upgrade(cfg, SCHEMA)
        report = asyncio.run(run_app(url, cfg, limit))
    out = DATA / ("quality-app-smoke.json" if limit else "quality-app.json")
    out.write_text(json.dumps(report, indent=1), encoding="utf-8")
    print("wrote", out)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("step", choices=["embed", "run", "app"])
    p.add_argument("--limit", type=int)
    p.add_argument(
        "--before-430",
        action="store_true",
        help="today's search with k1=1, b=0, as when the published figures were measured; one book",
    )
    a = p.parse_args()
    if a.before_430:
        designs.K1, designs.B = 1.0, 0.0
    if a.step == "embed":
        embed()
        return
    if a.step == "app":
        app_main(a.limit)
        return
    from alembic import command
    from alembic.config import Config
    from testcontainers.community.postgres import PostgresContainer

    pg = PostgresContainer(IMAGE, driver="asyncpg").with_name("book-rag-423-quality")
    pg.with_command("postgres -c shared_preload_libraries=timescaledb,pg_textsearch")
    pg.with_kwargs(mem_limit="2g", shm_size="256m")
    with pg:
        url = pg.get_connection_url()
        cfg = Config(str(fts_accent_sql.ALEMBIC_INI))
        cfg.set_main_option("sqlalchemy.url", url)
        command.upgrade(cfg, SCHEMA)
        report = asyncio.run(run(url, a.limit, a.before_430))
    out = DATA / (
        "quality-smoke.json" if a.limit else f"quality{'-before-430' * a.before_430}.json"
    )
    out.write_text(json.dumps(report, indent=1), encoding="utf-8")
    print("wrote", out)


if __name__ == "__main__":
    main()
