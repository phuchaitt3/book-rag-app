"""Retrieval settings swept as a set (#417). Rules: PREREG-417.md.

  embed    bge-m3 vectors of every other chunk size (stage 3; Ollama at OLLAMA_URL)
  search   both searches of the app, 60 deep, for every question, and how often the app's own
           retriever gives another order; writes results/searches-<stage>.json (needs Docker)
  pairs    question-passage pairs that stage 2 needs and that have no score yet, in shards for
           Kaggle, and the trial of 200 pairs that have one
  trial    the trial's scores against those of the app's reranker server
  collect  scores that finished Kaggle runs downloaded, into data/kaggle_scores.jsonl
  score    the figures of a stage, from the saved searches; no service needed
  sizes    the figures of the chunk sizes (stage 3); with --reranker on, today's size and each
           half's best two others, and the pairs that still have no score

Needs, in data/ (not in git): chunks.jsonl and book.json of experiments/book-testset, and
vectors.npz and rerank_scores.jsonl of #416. `--limit N` tries the first N questions of each set.
"""

# ruff: noqa: E402
from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
DATA, RESULTS = HERE / "data", HERE / "results"
os.environ.setdefault("WORK_DIR", str(DATA))
os.environ.setdefault("HTML_CHUNKS", str(ROOT / "experiments/book-testset/data/chunks.jsonl"))
sys.path[:0] = [str(HERE), str(ROOT / "experiments" / "far-context")]
import far_lib as f
import numpy as np
import run as far  # adds experiments/book-testset and infra/db to the path
import sweep_lib as s
from multichunk import load, norm

DEEP = 60


def book() -> Any:
    from book_rag.parsing import PageText, ParsedBook, Section

    raw = json.loads((ROOT / "experiments/book-testset/data/book.json").read_text("utf-8"))
    sections = tuple(
        Section(x["title"], x["path"], x["level"], tuple(PageText(**p) for p in x["segments"]))
        for x in raw["sections"]
    )
    return ParsedBook(raw["title"], raw["page_count"], sections)


def arms(stage: int) -> dict[str, list[dict[str, Any]]]:
    """Chunks per arm. Stage 1 uses the test set's own chunks, whose gold is recorded."""
    if stage == 1:
        return {"test set": load(far.CHUNKS)}
    b = book()
    return {z.name: s.chunk_texts(b, z) for z in s.SIZES}


def vector_file(arm: str) -> Path:
    return DATA / f"vec-{arm.replace('/', '-').replace(' ', '-')}.npy"


def embed() -> None:
    for arm, chunks in arms(3).items():
        if vector_file(arm).exists():
            continue
        started = time.perf_counter()
        np.save(vector_file(arm), asyncio.run(far.embed_all([c["text"] for c in chunks])))
        print(f"{arm}: {len(chunks)} chunks, {time.perf_counter() - started:.0f} s", flush=True)


async def ask(
    url: str, book_id: UUID, place: dict[UUID, int], rows: dict[str, list[dict[str, Any]]],
    queries: far.SavedQueries,
) -> dict[str, Any]:  # fmt: skip
    """Both searches for every question, and the check against the app's own retriever."""
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from book_rag.retrieval import HybridRetriever
    from book_rag_api.retrieval import SqlChunkSearcher

    engine = create_async_engine(url)
    searcher = SqlChunkSearcher(async_sessionmaker(engine))
    apps = {n: HybridRetriever(searcher, queries, candidates=n) for n in s.CANDIDATES}
    gate, differ = asyncio.Semaphore(4), dict.fromkeys(s.CANDIDATES, 0)

    async def one(question: str) -> dict[str, list[int]]:
        async with gate:
            [vector] = await queries.embed([question])
            found = {
                "vector": await searcher.vector_search([book_id], vector, DEEP, owner_id=far.OWNER),
                "text": await searcher.text_search([book_id], question, DEEP, owner_id=far.OWNER),
            }
            ids = {name: [place[c.id] for c in x] for name, x in found.items()}
            for n, app in apps.items():
                got = await app.retrieve([book_id], question, owner_id=far.OWNER, top_k=2 * DEEP)
                mine = s.fuse(ids["vector"], ids["text"], s.Config(n))
                differ[n] += [place[c.id] for c in got] != mine
        return ids

    out: dict[str, Any] = {}
    for name, set_rows in rows.items():
        found = await asyncio.gather(*(one(r["question"]) for r in set_rows))
        out[name] = {r["id"]: x for r, x in zip(set_rows, found, strict=True)}
    await engine.dispose()
    out["questions whose order differs from the app's"] = differ
    return out


def search(stage: int, limit: int | None) -> None:
    from alembic import command
    from alembic.config import Config as Alembic
    from throwaway_db import postgres

    rows, saved = far.questions(limit), np.load(DATA / "vectors.npz")
    queries = far.SavedQueries(
        {r["question"]: x for n in far.SETS for r, x in zip(rows[n], saved[n], strict=False)}
    )
    out = {}
    with postgres().with_name(f"sweep417-db-{stage}") as pg:
        base = pg.get_connection_url().rsplit("/", 1)[0]
        for number, (arm, chunks) in enumerate(arms(stage).items()):
            started = time.perf_counter()
            made = pg.exec(["createdb", "-U", pg.username, f"arm_{number}"])
            assert made.exit_code == 0, made.output
            cfg = Alembic(str(ROOT / "apps" / "api" / "alembic.ini"))
            cfg.set_main_option("sqlalchemy.url", f"{base}/arm_{number}")
            command.upgrade(cfg, "head")
            vectors = saved["plain"] if stage == 1 else np.load(vector_file(arm))
            texts, paths = [c["text"] for c in chunks], [c["section_path"] for c in chunks]
            book_id, place = asyncio.run(far.fill(f"{base}/arm_{number}", texts, paths, vectors))
            out[arm] = asyncio.run(ask(f"{base}/arm_{number}", book_id, place, rows, queries))
            differ = out[arm]["questions whose order differs from the app's"]
            print(f"{arm}: {time.perf_counter() - started:.0f} s, differ {differ}", flush=True)
    path = DATA / "smoke-searches.json" if limit else RESULTS / f"searches-{stage}.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(out), encoding="utf-8")
    print("wrote", path)


def searches(stage: int, arm: str) -> dict[str, Any]:
    found = json.loads((RESULTS / f"searches-{stage}.json").read_text("utf-8"))[arm]
    differ = found["questions whose order differs from the app's"]
    assert not any(differ.values()), f"{arm}: not the app's order, {differ}"
    return found


def fused(found: dict[str, Any], rows: list[dict[str, Any]], c: s.Config) -> list[list[int]]:
    return [s.fuse(found[r["id"]]["vector"], found[r["id"]]["text"], c) for r in rows]


def prompt_tokens(
    rows: list[dict[str, Any]], passed: Sequence[Sequence[int]], chunks: list[dict[str, Any]]
) -> list[int]:
    """Tokens of the app's own answer prompt, with the shipped answer model's tokenizer."""
    from tokenizers import Tokenizer

    from book_rag.retrieval import RetrievedChunk
    from book_rag_api.prompts import build_messages

    tok = Tokenizer.from_pretrained("Qwen/Qwen2.5-0.5B-Instruct")
    title = load(far.CHUNKS)[0]["book_title"]
    out = []
    for r, ids in zip(rows, passed, strict=True):
        found = [
            RetrievedChunk(uuid4(), chunks[i]["text"], None, chunks[i]["section_path"]) for i in ids
        ]
        messages = build_messages(r["question"], title, found)
        out.append(sum(len(tok.encode(m.content).ids) + 5 for m in messages) + 3)  # chat markers
    return out


def grid(mode: str) -> list[s.Config]:
    depths = s.DEPTHS if mode == "on" else (0,)
    return [s.Config(c, k, d) for c in s.CANDIDATES for k in s.RRF_K for d in depths]


def key(question: str, passage: str) -> str:
    return far.SavedReranker._key(question, passage)


def saved_scores() -> dict[str, float]:
    """Scores of the app's reranker server (#416), then those made on Kaggle."""
    out: dict[str, float] = {}
    for name in ("kaggle_scores.jsonl", "rerank_scores.jsonl"):  # the app's own score wins
        if (DATA / name).exists():
            out |= {r["k"]: r["s"] for r in load(DATA / name)}
    return out


def pack(pairs: Sequence[tuple[str, str]], name: str) -> None:
    """One Kaggle run's work, each question and passage once, to stay under the size limit."""
    q, d = (list(dict.fromkeys(p[i] for p in pairs)) for i in (0, 1))
    at_q, at_d = ({x: i for i, x in enumerate(xs)} for xs in (q, d))
    out = DATA / "kaggle" / f"{name}.json"
    out.parent.mkdir(exist_ok=True)
    work = {"q": q, "d": d, "p": [[at_q[a], at_d[b]] for a, b in pairs]}
    out.write_text(json.dumps(work, ensure_ascii=False), encoding="utf-8")


def trial_heads() -> dict[str, list[str]]:
    """Today's 20 passages of 10 blind questions (seed 417), all scored in #416."""
    chunks, rows = load(far.CHUNKS), far.questions(None)["blind"]
    rows = random.Random(s.SEED).sample(rows, 10)
    heads = fused(searches(1, "test set")["blind"], rows, s.TODAY["on"])
    return {
        r["question"]: [chunks[i]["text"] for i in x[:20]] for r, x in zip(rows, heads, strict=True)
    }


def pairs(shards: int) -> None:
    chunks, rows, found = load(far.CHUNKS), far.questions(None), searches(1, "test set")
    have = saved_scores()
    deepest = max(s.DEPTHS)  # a smaller depth needs no other pair
    small = [s.Config(c, 60, deepest) for c in (30, 50)]
    full = [s.Config(c, k, deepest) for c in s.CANDIDATES for k in s.RRF_K]
    need: dict[tuple[str, str], None] = {}
    count = {}
    for name, configs in (("smaller grid", small), ("full grid", full)):
        for set_name in far.SETS:
            for c in configs:
                ranked = fused(found[set_name], rows[set_name], c)
                for r, x in zip(rows[set_name], ranked, strict=True):
                    pair = [(r["question"], chunks[i]["text"]) for i in x[:deepest]]
                    need |= {p: None for p in pair if key(*p) not in have}
        count[name] = len(need)
    todo = list(need)
    for i in range(shards):
        pack(todo[i::shards], f"sweep-{i + 1}")
    pack([(q, d) for q, ds in trial_heads().items() for d in ds], "sweep-trial")
    print(json.dumps({"already scored": len(have), "to score": count, "shards": shards}))


def trial() -> None:
    """The plan's check: 99% of scores within 0.01, and the same order but for near-equal ones."""
    folder = ROOT / "build/kaggle/sweep-trial-output"
    new = {r["k"]: r["s"] for r in load(folder / "scores.jsonl")}
    old = {r["k"]: r["s"] for r in load(DATA / "rerank_scores.jsonl")}
    gaps, swapped = [], 0
    for question, passages in trial_heads().items():
        a, b = (np.array([x[key(question, p)] for p in passages]) for x in (old, new))
        gaps += list(np.abs(a - b))
        # Pairs in another order, unless the app's two scores are themselves within 0.01.
        apart = np.abs(a[:, None] - a[None]) >= 0.01
        swapped += int((apart & ((a[:, None] > a[None]) != (b[:, None] > b[None]))).sum()) // 2
    share = float(np.mean(np.array(gaps) < 0.01))
    out = {
        "pairs": len(gaps),
        "within 0.01 %": round(100 * share, 1),
        "largest gap": round(float(max(gaps)), 5),
        "pairs in another order": swapped,
        "pass": share >= 0.99 and not swapped,
        "run": json.loads((folder / "facts.json").read_text("utf-8")),
    }
    (RESULTS / "kaggle-trial.json").write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(out, indent=1))


def collect() -> None:
    have = (
        {r["k"]: r for r in load(DATA / "kaggle_scores.jsonl")}
        if (DATA / "kaggle_scores.jsonl").exists()
        else {}
    )
    before = len(have)
    for folder in sorted((ROOT / "build/kaggle").glob("sweep-[0-9]*-output")):
        have |= {r["k"]: r for r in load(folder / "scores.jsonl")}
    with (DATA / "kaggle_scores.jsonl").open("w", encoding="utf-8") as out:
        out.writelines(json.dumps(r) + "\n" for r in have.values())
    print(f"{len(have) - before} new scores, {len(have)} from Kaggle in all")


def reranked(
    question: str,
    order: list[int],
    depth: int,
    chunks: list[dict[str, Any]],
    scores: dict[str, float],
) -> list[int]:
    return s.rerank(order, depth, lambda i: scores[key(question, chunks[i]["text"])])


def orders(mode: str, set_name: str, configs: list[s.Config]) -> dict[s.Config, list[list[int]]]:
    chunks, rows = load(far.CHUNKS), far.questions(None)[set_name]
    found = searches(1, "test set")[set_name]
    if mode == "off":
        return {c: fused(found, rows, c) for c in configs}
    scores = saved_scores()
    return {
        c: [
            reranked(r["question"], x, c.depth, chunks, scores)
            for r, x in zip(rows, fused(found, rows, c), strict=True)
        ]
        for c in configs
    }


def recalls(ranked: list[list[int]], rows: list[dict[str, Any]], top_k: int) -> np.ndarray:
    return np.array([f.recall(x[:top_k], r["groups"]) for x, r in zip(ranked, rows, strict=True)])


def label(c: s.Config) -> str:
    return f"{c.candidates} candidates, k {c.k}" + (f", depth {c.depth}" if c.depth else "")


def score(mode: str) -> None:
    """Stage 1 (reranker off) or stage 2 (on): the grid, the choice and the top_k table."""
    chunks, questions, today = load(far.CHUNKS), far.questions(None), s.TODAY[mode]
    rows = questions["blind"]
    half = s.halves([r["source_chunk"] for r in rows])
    ranked = orders(mode, "blind", grid(mode))
    hits = {c: recalls(x, rows, 6) for c, x in ranked.items()}
    multi_today = orders(mode, "multi", [today])[today]
    lengths = [len(c["text"]) for c in chunks]
    rates = {k: recalls(ranked[today], rows, k) for k in s.TOP_K}
    report: dict[str, Any] = {
        "questions": {"blind": len(rows), "half A": int(half.sum())},
        "setup check, hit % at 5": round(100 * float(recalls(ranked[today], rows, 5).mean()), 1),
        "today": f.mean_ci(hits[today], s.SEED),
        "choice": s.two_way(hits, half, today, s.config_ties(today)),
        "questions lost by a cheaper value": s.cheaper(hits, today),
        "grid at 6": {
            label(c): {
                "hit": round(100 * float(h.mean()), 1),
                "minus today": f.paired(h, hits[today], s.SEED),
                "mrr@10": round(
                    float(
                        np.mean(
                            [
                                s.reciprocal_rank(x, r["groups"][0])
                                for x, r in zip(ranked[c], rows, strict=True)
                            ]
                        )
                    ),
                    3,
                ),
            }
            for c, h in hits.items()
        },
        "top_k": {},
        "top_k to test on answers": {
            name: s.smallest_near_20({k: float(r[rows_].mean()) for k, r in rates.items()})
            for name, rows_ in (("half A", half), ("half B", ~half), ("all", half | ~half))
        },
    }
    for k in s.TOP_K:
        passed = [x[:k] for x in ranked[today]]
        tokens = prompt_tokens(rows, passed, chunks)
        report["top_k"][k] = {
            "hit": f.mean_ci(rates[k], s.SEED),
            "multi recall (exploratory)": f.mean_ci(
                recalls(multi_today, questions["multi"], k), s.SEED
            ),
            "chars": round(float(np.mean([f.size(x, lengths) for x in passed]))),
            "tokens mean": round(float(np.mean(tokens))),
            "tokens median": int(np.median(tokens)),
            "tokens max": max(tokens),
            "over context %": round(
                100 * float(np.mean([t > far.NUM_CTX - far.ANSWER_TOKENS for t in tokens])), 1
            ),
        }
    path = RESULTS / f"scores-reranker-{mode}.json"
    path.write_text(json.dumps(report, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print("wrote", path)


def evidence_groups(chunks: list[dict[str, Any]]) -> dict[str, list[list[list[int]]]]:
    """Gold chunks of every question for another chunk size: those that hold the whole sentence."""
    texts, rows = [norm(c["text"]) for c in chunks], far.questions(None)

    def holding(evidence: Sequence[str]) -> list[int]:
        wanted = [norm(e) for e in evidence]
        return [i for i, x in enumerate(texts) if any(w in x for w in wanted)]

    return {
        "blind": [[holding([r["evidence"]])] for r in rows["blind"]],
        "multi": [
            [
                holding([x["evidence"], *(a["evidence"] for a in x.get("alternatives", []))])
                for x in r["required"]
            ]
            for r in rows["multi"]
        ],
    }


def sizes(mode: str) -> None:
    rows, all_chunks, today = far.questions(None), arms(3), s.Size()
    half = s.halves([r["source_chunk"] for r in rows["blind"]])
    options, scores = s.SIZES, saved_scores()
    if mode == "on":
        before = json.loads((RESULTS / "scores-sizes-off.json").read_text("utf-8"))
        options = [z for z in s.SIZES if z.name in before["sizes for the reranker"]]
    length = {n: [len(c["text"]) for c in x] for n, x in all_chunks.items()}
    need: dict[tuple[str, str], None] = {}
    ranked: dict[s.Size, dict[str, list[list[int]]]] = {}
    for z in options:
        found, chunks = searches(3, z.name), all_chunks[z.name]
        ranked[z] = {}
        for name in far.SETS:
            order = fused(found[name], rows[name], s.Config())
            if mode == "on":
                pairs_ = [
                    [(r["question"], chunks[i]["text"]) for i in x[: z.depth]]
                    for r, x in zip(rows[name], order, strict=True)
                ]
                missing = {p: None for ps in pairs_ for p in ps if key(*p) not in scores}
                need |= missing
                if not missing:
                    order = [
                        reranked(r["question"], x, z.depth, chunks, scores)
                        for r, x in zip(rows[name], order, strict=True)
                    ]
            ranked[z][name] = order
    if need:
        for i in range(10):
            pack(list(need)[i::10], f"sweep-{i + 1}")
        print(f"{len(need)} pairs have no score; wrote them for 10 Kaggle runs")
        return
    budget = {n: [f.size(x[:6], length[today.name]) for x in ranked[today][n]] for n in far.SETS}
    hits: dict[s.Size, np.ndarray] = {}
    report: dict[str, Any] = {"arms": {}}
    for z, orders_ in ranked.items():
        gold, chunks = evidence_groups(all_chunks[z.name]), all_chunks[z.name]
        passed = {
            n: [
                s.nearest_length(x, length[z.name], b)
                for x, b in zip(orders_[n], budget[n], strict=True)
            ]
            for n in far.SETS
        }
        got = {
            n: np.array([f.recall(x, g) for x, g in zip(passed[n], gold[n], strict=True)])
            for n in far.SETS
        }
        hits[z] = got["blind"]
        tokens = prompt_tokens(rows["blind"], passed["blind"], chunks)
        report["arms"][z.name] = {
            "chunks in the book": len(chunks),
            "questions whose sentence no chunk holds": sum(not g[0] for g in gold["blind"]),
            "depth": z.depth if mode == "on" else 0,
            "passed, mean": round(float(np.mean([len(x) for x in passed["blind"]])), 1),
            "chars": round(float(np.mean([f.size(x, length[z.name]) for x in passed["blind"]]))),
            "tokens mean": round(float(np.mean(tokens))),
            "hit": f.mean_ci(got["blind"], s.SEED),
            "multi recall (exploratory)": f.mean_ci(got["multi"], s.SEED),
        }
    for z in hits:
        report["arms"][z.name]["minus today"] = f.paired(hits[z], hits[today], s.SEED)
    ties = s.size_ties(today)
    report["choice"] = s.two_way(hits, half, today, ties)
    if mode == "off":
        others = {z: h for z, h in hits.items() if z != today}
        picked = {z for x in (half, ~half) for z in s.best(others, x, ties)[:2]}
        report["sizes for the reranker"] = [z.name for z in s.SIZES if z in picked | {today}]
    path = RESULTS / f"scores-sizes-{mode}.json"
    path.write_text(json.dumps(report, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print("wrote", path)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "step", choices=["embed", "search", "pairs", "trial", "collect", "score", "sizes"]
    )
    p.add_argument("--stage", type=int, choices=[1, 3], default=1)
    p.add_argument("--reranker", choices=["off", "on"], default="off")
    p.add_argument("--limit", type=int)
    p.add_argument("--shards", type=int, default=10)
    a = p.parse_args()
    if a.step == "embed":
        embed()
    elif a.step == "search":
        search(a.stage, a.limit)
    elif a.step == "pairs":
        pairs(a.shards)
    elif a.step == "trial":
        trial()
    elif a.step == "collect":
        collect()
    elif a.step == "sizes":
        sizes(a.reranker)
    else:
        score(a.reranker)


if __name__ == "__main__":
    main()
