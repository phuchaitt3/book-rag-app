"""Response times of the retrieval sweep (#417, stage 4), through the app's own clients.

  rerank  the reranker server, for every depth
  search  both searches in Postgres, for every number of candidates
  first   the first token of the shipped answer model, for every top_k

20 blind questions (seed 417), one at a time after 3 warm-ups. A round asks every question once and
gives each the next value, so all values share every round and no question is asked twice in a row.
A round in which programs outside Docker and this script use over 10% of the processors is asked
again, at most three times; the limit is our own choice. The time of a fixed piece of processor work
is recorded but decides nothing: the measured services slow it too. `timing_417.sh`
starts the services and records the hardware.
"""

from __future__ import annotations

import asyncio
import json
import os
import random
import statistics
import sys
import time
from collections.abc import Awaitable, Callable, Iterator, Sequence
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.append(str(Path.home() / "claude-config" / "scripts"))
import numpy as np
import sweep as w
import sweep_lib as s
from gpu_run import OthersWatch  # the machine's shared tool: processor use of every program

QUESTIONS, WARM_UPS, DISTURBED_PCT, RERUNS = 20, 3, 10.0, 3
MODEL = "qwen2.5:0.5b-instruct"
Measure = Callable[[int, int], Awaitable[float]]


def probe() -> float:
    started = time.perf_counter()
    total = 0
    for i in range(100_000):
        total += i * i
    return time.perf_counter() - started


async def rounds(label: str, values: Sequence[int], n: int, one: Measure) -> dict[str, Any]:
    """`one(question number, value)` gives milliseconds."""
    for q in range(WARM_UPS):
        await one(q % n, values[-1])
    calm = statistics.median(probe() for _ in range(50))
    kept: dict[int, list[float]] = {v: [] for v in values}
    rejected, machine = [], []
    for r in range(len(values)):
        for attempt in range(RERUNS + 1):
            probes, got, watch = [], [], OthersWatch()
            watch.sample()
            for q in range(n):
                probes.append(probe())
                value = values[(q + r) % len(values)]
                got.append((value, await one(q, value)))
            watch.sample()
            state = {
                "round": r,
                "attempt": attempt,
                **watch.stop(),
                "fixed work, times calm": round(statistics.median(probes) / calm, 2),
            }
            print(label, json.dumps(state), flush=True)
            machine.append(state)
            # A trial only has to reach every step.
            if state["others_pct"] <= DISTURBED_PCT or n < QUESTIONS:
                break
            rejected.append({"round": r, "attempt": attempt, "ms": got})
        else:
            raise SystemExit(f"{label}: round {r} disturbed {RERUNS + 1} times; stopped")
        for value, ms in got:
            kept[value].append(ms)
    return {
        "values": {
            v: {
                "n": len(x),
                "median ms": round(statistics.median(x), 1),
                "range ms": [round(min(x), 1), round(max(x), 1)],
            }
            for v, x in kept.items()
        },
        "ms": {v: [round(m, 1) for m in x] for v, x in kept.items()},
        "disturbed rounds": rejected,
        "other programs per round": machine,
    }


def sample(limit: int) -> tuple[list[dict[str, Any]], list[list[int]], list[dict[str, Any]]]:
    rows = random.Random(s.SEED).sample(w.far.questions(None)["blind"], QUESTIONS)[:limit]
    found = w.searches(1, "test set")["blind"]
    return rows, w.fused(found, rows, s.Config(50)), w.load(w.far.CHUNKS)


async def rerank(limit: int) -> dict[str, Any]:
    from book_rag.providers.tei import TeiReranker

    rows, order, chunks = sample(limit)
    client = TeiReranker(w.far.TEI, timeout=120)

    async def one(q: int, depth: int) -> float:
        texts = [chunks[i]["text"] for i in order[q][:depth]]
        started = time.perf_counter()
        await client.rerank(rows[q]["question"], texts)
        return 1000 * (time.perf_counter() - started)

    return await rounds("rerank", s.DEPTHS, len(rows), one)


def search(limit: int) -> dict[str, Any]:
    from alembic import command
    from alembic.config import Config as Alembic
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from throwaway_db import postgres

    from book_rag_api.retrieval import SqlChunkSearcher

    rows, _, chunks = sample(limit)
    saved = np.load(w.DATA / "vectors.npz")
    place = {r["id"]: i for i, r in enumerate(w.far.questions(None)["blind"])}
    vectors = [saved["blind"][place[r["id"]]].tolist() for r in rows]

    async def run(url: str) -> dict[str, Any]:
        book, _ = await w.far.fill(
            url, [c["text"] for c in chunks], [c["section_path"] for c in chunks], saved["plain"]
        )
        engine = create_async_engine(url)
        searcher = SqlChunkSearcher(async_sessionmaker(engine))

        async def one(q: int, candidates: int) -> float:
            started = time.perf_counter()
            await asyncio.gather(  # as HybridRetriever does
                searcher.vector_search([book], vectors[q], candidates, owner_id=w.far.OWNER),
                searcher.text_search([book], rows[q]["question"], candidates, owner_id=w.far.OWNER),
            )
            return 1000 * (time.perf_counter() - started)

        out = await rounds("search", s.CANDIDATES, len(rows), one)
        await engine.dispose()
        return out

    with postgres().with_name("sweep417-timing-db") as pg:
        cfg = Alembic(str(w.ROOT / "apps" / "api" / "alembic.ini"))
        cfg.set_main_option("sqlalchemy.url", pg.get_connection_url())
        command.upgrade(cfg, "head")
        return asyncio.run(run(pg.get_connection_url()))


async def first(limit: int) -> dict[str, Any]:
    from uuid import uuid4

    from book_rag.providers.ollama import OllamaLLM, http_post
    from book_rag.retrieval import RetrievedChunk
    from book_rag_api.prompts import build_messages

    rows, order, chunks = sample(limit)
    prompt_tokens: dict[int, list[int]] = {k: [] for k in s.TOP_K}
    last: dict[str, Any] = {}

    def short(url: str, payload: dict[str, Any]) -> Iterator[dict[str, Any]]:
        # The first token does not depend on the answer's length, so 4 tokens are enough.
        payload = {**payload, "options": {**payload["options"], "num_predict": 4}}
        for line in http_post(url, payload):
            last.update(line)
            yield line

    llm = OllamaLLM(MODEL, w.far.OLLAMA, post=short)

    async def one(q: int, top_k: int) -> float:
        found = [
            RetrievedChunk(uuid4(), chunks[i]["text"], None, chunks[i]["section_path"])
            for i in order[q][:top_k]
        ]
        messages = build_messages(rows[q]["question"], chunks[0]["book_title"], found)
        started, at = time.perf_counter(), 0.0
        async for _ in llm.stream(messages):
            at = at or time.perf_counter()
        prompt_tokens[top_k].append(last.get("prompt_eval_count", 0))
        return 1000 * (at - started)

    out = await rounds("first token", s.TOP_K, len(rows), one)
    out["prompt tokens the server read"] = {
        k: {"median": int(statistics.median(x)), "min": min(x), "max": max(x)}
        for k, x in prompt_tokens.items()
        if x
    }
    return out


def main() -> None:
    step, limit = sys.argv[1], int(os.environ.get("LIMIT", QUESTIONS))
    steps: dict[str, Callable[[], dict[str, Any]]] = {
        "rerank": lambda: asyncio.run(rerank(limit)),
        "search": lambda: search(limit),
        "first": lambda: asyncio.run(first(limit)),
    }
    out = steps[step]()
    out["hardware"] = os.environ.get("HARDWARE", "").splitlines()
    smoke = limit < QUESTIONS
    path = w.DATA / f"smoke-timing-{step}.json" if smoke else w.RESULTS / f"timing-{step}.json"
    path.write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(out["values"]), "wrote", path, flush=True)


if __name__ == "__main__":
    main()
