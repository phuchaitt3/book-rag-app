"""Section titles in the indexed text, and passing neighbours (#416). Rules: PREREG-416.md.

  embed   bge-m3 vectors of the chunks (plain and with the section path) and the questions (Ollama)
  search  arms B, T1 and T2 through the app's own retriever, each in its own database; writes
          rankings.json (needs the vectors, Docker, and the reranker at RERANKER_URL)
  score   every figure of the result page, from rankings.json; no service needed

`run_416.sh` starts the services and runs all three. `--limit N` uses the first N questions of each
set and writes to WORK only. Reranker scores are kept in WORK as they arrive, so a restart goes on.
"""

# ruff: noqa: E402
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import sys
import time
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BOOK = ROOT / "experiments" / "book-testset"
sys.path[:0] = [str(HERE), str(BOOK), str(ROOT / "infra" / "db")]
import far_lib as f
import numpy as np
from multichunk import copies_of, load, norm, proper_names

CHUNKS = Path(
    os.environ.get("HTML_CHUNKS", ROOT.parent / "main/experiments/book-testset/data/chunks.jsonl")
)
WORK = Path(os.environ.get("WORK_DIR", HERE / "data"))
RESULTS = HERE / "results"
OLLAMA = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11437")
TEI = os.environ.get("RERANKER_URL", "http://127.0.0.1:18416")
ARMS = ("B", "T1", "T2")
SETS = ("blind", "multi")
KEEP = 60  # both searches return 30, so a fused ranking has at most 60 chunks
NUM_CTX, ANSWER_TOKENS = 8192, 512
OWNER = "o"


def questions(limit: int | None) -> dict[str, list[dict[str, Any]]]:
    chunks = load(CHUNKS)
    assert len(chunks) == 359
    blind = [r for r in load(BOOK / "questions.jsonl") if r["kind"] == "blind"]
    multi = load(BOOK / "questions.multi.jsonl")
    assert (len(blind), len(multi)) == (208, 40)
    for r in blind:
        r["groups"] = [copies_of(r["evidence"], chunks)]
        assert r["groups"][0], r["id"]
    for r in multi:
        r["groups"] = r["gold_groups"]
    return {"blind": blind[:limit], "multi": multi[:limit]}


def titled(chunk: dict[str, Any]) -> str:
    return f"{chunk['section_path']}\n{chunk['text']}"


def embedder() -> Any:
    from book_rag.providers.ollama import OllamaEmbedder

    return OllamaEmbedder("bge-m3", 1024, OLLAMA)


async def embed_all(texts: list[str]) -> np.ndarray:
    out: list[Any] = []
    for i in range(0, len(texts), 32):
        out += await embedder().embed(texts[i : i + 32])
    return np.asarray(out, dtype=np.float32)


def embed() -> None:
    WORK.mkdir(parents=True, exist_ok=True)
    chunks, q = load(CHUNKS), questions(None)
    started = time.perf_counter()
    np.savez(
        WORK / "vectors.npz",
        plain=asyncio.run(embed_all([c["text"] for c in chunks])),
        titled=asyncio.run(embed_all([titled(c) for c in chunks])),
        **{s: asyncio.run(embed_all([r["question"] for r in q[s]])) for s in SETS},
    )
    print(f"embedded in {time.perf_counter() - started:.0f} s", flush=True)


class SavedQueries:
    """Gives the retriever the saved question vectors."""

    dimension = 1024

    def __init__(self, vectors: dict[str, np.ndarray]) -> None:
        self._vectors = vectors

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._vectors[t].tolist() for t in texts]


class SavedReranker:
    """The app's reranker client; every score is appended to a file and never asked for twice."""

    def __init__(self, path: Path) -> None:
        from book_rag.providers.tei import TeiReranker

        self._inner, self._path = TeiReranker(TEI, timeout=120), path
        self.asked = 0
        self._scores: dict[str, float] = {}
        if path.exists():
            self._scores = {r["k"]: r["s"] for r in load(path)}

    @staticmethod
    def _key(query: str, text: str) -> str:
        return hashlib.sha256(f"{query}\0{text}".encode()).hexdigest()[:32]

    async def rerank(self, query: str, documents: Sequence[str]) -> list[float]:
        keys = [self._key(query, d) for d in documents]
        new = [i for i, k in enumerate(keys) if k not in self._scores]
        if new:
            self.asked += len(new)
            scores = await self._inner.rerank(query, [documents[i] for i in new])
            with self._path.open("a", encoding="utf-8") as out:
                for i, s in zip(new, scores, strict=True):
                    self._scores[keys[i]] = s
                    out.write(json.dumps({"k": keys[i], "s": s}) + "\n")
        return [self._scores[k] for k in keys]


async def fill(
    url: str, texts: list[str], paths: list[str], vectors: np.ndarray
) -> tuple[UUID, dict[UUID, int]]:
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine

    book, ids = uuid4(), [uuid4() for _ in texts]
    engine = create_async_engine(url)
    async with engine.begin() as conn:
        await conn.execute(
            text("INSERT INTO books (id, title, owner_id) VALUES (:i, 'book', :o)"),
            {"i": book, "o": OWNER},
        )
        await conn.execute(
            text(
                "INSERT INTO chunks (id, book_id, ordinal, text, section_path, embedding)"
                " VALUES (:i, :b, :o, :t, :p, CAST(:v AS vector))"
            ),
            [
                {"i": i, "b": book, "o": o, "t": t, "p": p, "v": str(v.tolist())}
                for o, (i, t, p, v) in enumerate(zip(ids, texts, paths, vectors, strict=True))
            ],
        )
        await conn.execute(text("ANALYZE"))
    await engine.dispose()
    return book, {id_: o for o, id_ in enumerate(ids)}


async def rank(
    url: str, book: UUID, place: dict[UUID, int], rows: dict[str, list[dict[str, Any]]],
    queries: SavedQueries, reranker: SavedReranker | None,
) -> dict[str, dict[str, list[int]]]:  # fmt: skip
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from book_rag.retrieval import HybridRetriever
    from book_rag_api.retrieval import SqlChunkSearcher

    engine = create_async_engine(url)
    retriever = HybridRetriever(SqlChunkSearcher(async_sessionmaker(engine)), queries, reranker)
    gate = asyncio.Semaphore(4)

    async def one(question: str) -> list[int]:
        async with gate:
            found = await retriever.retrieve([book], question, owner_id=OWNER, top_k=KEEP)
        # A failed reranker falls back to the fused order; that must not pass for a result.
        assert reranker is None or found[0].reranked, "the reranker did not answer"
        return [place[c.id] for c in found]

    out = {}
    for name, set_rows in rows.items():
        found = await asyncio.gather(*(one(r["question"]) for r in set_rows))
        out[name] = {r["id"]: x for r, x in zip(set_rows, found, strict=True)}
    await engine.dispose()
    return out


def search(limit: int | None) -> None:
    from alembic import command
    from alembic.config import Config
    from throwaway_db import postgres

    chunks, rows, v = load(CHUNKS), questions(limit), np.load(WORK / "vectors.npz")
    plain, with_title = [c["text"] for c in chunks], [titled(c) for c in chunks]
    paths = [c["section_path"] for c in chunks]
    content = {
        "B": (plain, v["plain"]), "T1": (plain, v["titled"]), "T2": (with_title, v["titled"]),
    }  # fmt: skip
    queries = SavedQueries(
        {r["question"]: x for s in SETS for r, x in zip(rows[s], v[s], strict=False)}
    )
    reranker = SavedReranker(WORK / "rerank_scores.jsonl")
    rankings: dict[str, Any] = {}
    with postgres().with_name("far416-db") as pg:
        base = pg.get_connection_url()
        for arm in ARMS:
            made = pg.exec(["createdb", "-U", pg.username, f"arm_{arm.lower()}"])
            assert made.exit_code == 0, made.output
            url = base.rsplit("/", 1)[0] + f"/arm_{arm.lower()}"
            cfg = Config(str(ROOT / "apps" / "api" / "alembic.ini"))
            cfg.set_main_option("sqlalchemy.url", url)
            command.upgrade(cfg, "head")
            book, place = asyncio.run(fill(url, content[arm][0], paths, content[arm][1]))
            for mode, model in (("off", None), ("on", reranker)):
                started, asked = time.perf_counter(), reranker.asked
                rankings[f"{arm}/{mode}"] = asyncio.run(
                    rank(url, book, place, rows, queries, model)
                )
                print(
                    f"{arm} reranker {mode}: {time.perf_counter() - started:.0f} s,"
                    f" {reranker.asked - asked} pairs scored",
                    flush=True,
                )
    out = WORK / "smoke-rankings.json" if limit else RESULTS / "rankings.json"
    out.write_text(json.dumps(rankings), encoding="utf-8")
    print("wrote", out)


def prompt_tokens(rows: list[dict[str, Any]], sets: list[list[int]]) -> list[int]:
    """Tokens of the app's own answer prompt, with the shipped answer model's tokenizer."""
    from tokenizers import Tokenizer

    from book_rag.retrieval import RetrievedChunk
    from book_rag_api.prompts import build_messages

    tok = Tokenizer.from_pretrained("Qwen/Qwen2.5-0.5B-Instruct")
    chunks = load(CHUNKS)
    out = []
    for r, passed in zip(rows, sets, strict=True):
        found = [
            RetrievedChunk(uuid4(), chunks[i]["text"], None, chunks[i]["section_path"])
            for i in passed
        ]
        messages = build_messages(r["question"], chunks[0]["book_title"], found)
        out.append(sum(len(tok.encode(m.content).ids) + 5 for m in messages) + 3)  # chat markers
    return out


def far_names(rows: list[dict[str, Any]], chunks: list[dict[str, Any]]) -> dict[str, Any]:
    """Blind questions with a proper name that none of their gold chunks has."""
    texts = [norm(c["text"]) for c in chunks]
    sections = [norm(c["section_path"]) for c in chunks]
    order = ["gold chunk", "section path", "neighbour", "elsewhere", "not in the book"]
    places, dependent, named = Counter[str](), [], 0
    for r in rows:
        names = [norm(n) for n in proper_names(r["question"])]
        named += bool(names)
        gold = set(r["groups"][0])
        worst = max((order.index(f.where_is(n, gold, texts, sections)) for n in names), default=0)
        if worst:
            places[order[worst]] += 1
            dependent.append(r["id"])
    return {"with a name": named, "farthest name is in": dict(places), "ids": dependent}


def score(limit: int | None) -> None:
    source = WORK / "smoke-rankings.json" if limit else RESULTS / "rankings.json"
    rankings = json.loads(source.read_text(encoding="utf-8"))
    chunks, rows = load(CHUNKS), questions(limit)
    lengths, paths = [len(c["text"]) for c in chunks], [c["section_path"] for c in chunks]
    report: dict[str, Any] = {"questions": {s: len(rows[s]) for s in SETS}}
    for mode in ("off", "on"):
        for s in SETS:
            groups = [r["groups"] for r in rows[s]]
            ranked = {a: [rankings[f"{a}/{mode}"][s][r["id"]] for r in rows[s]] for a in ARMS}
            passed = {a: [x[: f.HITS] for x in ranked[a]] for a in ARMS}
            for hits in (f.HITS, 6):
                sets = [f.passed_sets(x, paths, lengths, hits) for x in ranked["B"]]
                for arm in sets[0]:
                    passed[arm if hits == f.HITS else f"{arm} at 6"] = [x[arm] for x in sets]
            got = {
                a: np.array([f.recall(x, g) for x, g in zip(p, groups, strict=True)])
                for a, p in passed.items()
            }
            out: dict[str, Any] = {"arms": {}, "differences": {}}
            for a, p in passed.items():
                tokens = prompt_tokens(rows[s], p)
                out["arms"][a] = {
                    "recall": f.mean_ci(got[a]),
                    "hit": f.mean_ci((got[a] > 0).astype(float)),
                    "chunks": round(float(np.mean([len(x) for x in p])), 1),
                    "chars": round(float(np.mean([f.size(x, lengths) for x in p]))),
                    "tokens median": int(np.median(tokens)),
                    "tokens max": max(tokens),
                    "over context %": round(
                        100 * float(np.mean([t > NUM_CTX - ANSWER_TOKENS for t in tokens])), 1
                    ),
                }
            for a in ARMS:
                first = [f.recall(x[:1], g) for x, g in zip(ranked[a], groups, strict=True)]
                out["arms"][a]["at 1"] = f.mean_ci(np.array(first))
            pairs = [("T1", "B"), ("T2", "B"), ("N", "B"), ("N", "B-long"), ("N-same", "B")]
            for new, base in pairs:
                out["differences"][f"{new} - {base}"] = f.paired(got[new], got[base])
            report[f"{s}, reranker {mode}"] = out
    far = far_names(rows["blind"], chunks)
    ids = far.pop("ids")
    for mode in ("off", "on"):
        hit = {
            r["id"]: f.recall(rankings[f"B/{mode}"]["blind"][r["id"]][: f.HITS], r["groups"])
            for r in rows["blind"]
        }
        split = {"dependent": [hit[i] for i in ids]}
        split["others"] = [h for i, h in hit.items() if i not in ids]
        far[f"Hit@5 of B, reranker {mode}"] = {
            k: {"n": len(x), **f.mean_ci(np.array(x))} for k, x in split.items() if x
        }
    report["names outside the gold chunk"] = far
    out_path = WORK / "smoke-scores.json" if limit else RESULTS / "scores.json"
    out_path.write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
    print("wrote", out_path)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("step", choices=["embed", "search", "score"])
    p.add_argument("--limit", type=int)
    a = p.parse_args()
    if a.step == "embed":
        embed()
    elif a.step == "search":
        search(a.limit)
    else:
        score(a.limit)


if __name__ == "__main__":
    main()
