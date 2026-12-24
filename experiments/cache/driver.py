"""Measures the cache options of PREREG-513.md inside the Compose network (#513).

Run through run.py, which starts the right services and records the hardware. Each part appends its
rows to results/<full|trial>.jsonl; report.py computes the tables from that file.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import statistics
import time
import tracemalloc
import urllib.request
from array import array
from collections.abc import Awaitable, Callable, Iterator, Sequence
from pathlib import Path
from typing import Any
from uuid import uuid4

import cachelib
from redis.asyncio import Redis
from report import traffic
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from book_rag.providers import OllamaEmbedder, OllamaLLM
from book_rag.providers.ollama import http_post
from book_rag.providers.tei import TeiReranker
from book_rag.retrieval import HybridRetriever, RetrievedChunk
from book_rag_api.config import Settings
from book_rag_api.db import create_engine
from book_rag_api.models import Book, Chunk, IngestionJob
from book_rag_api.prompts import build_messages
from book_rag_api.retrieval import SqlChunkSearcher
from book_rag_api.routers.chat import abstain_reason, answer_events

HERE = Path(__file__).parent
OWNER, TOP_K, DIM = "bench-owner", 6, 1024
BATCH, RERUNS, DISTURBED = 26, 3, 1.3
Row = dict[str, Any]


class Out:
    def __init__(self, trial: bool) -> None:
        name = "trial" if trial else "full"
        self.trial, self.path = trial, HERE / "results" / f"{name}.jsonl"
        self.private = HERE / "out" / name  # book text and answers: not committed
        self.path.parent.mkdir(exist_ok=True)
        self.private.mkdir(parents=True, exist_ok=True)

    def row(self, part: str, **values: Any) -> None:
        with self.path.open("a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps({"part": part, **values}, ensure_ascii=False) + "\n")


def read_jsonl(path: str | Path) -> list[Row]:
    return [json.loads(x) for x in Path(path).read_text(encoding="utf-8").splitlines() if x]


def questions(kind: str) -> list[Row]:
    return [q for q in read_jsonl("/questions.jsonl") if q["kind"] == kind]


def probe() -> float:
    """A fixed piece of processor work: it slows down only when something else uses the machine."""
    started = time.perf_counter()
    total = 0
    for i in range(100_000):
        total += i * i
    return time.perf_counter() - started


async def in_batches(
    out: Out,
    label: str,
    items: Sequence[Any],
    size: int,
    one: Callable[[Any], Awaitable[Row]],
    after: Callable[[bool], Awaitable[None]] | None = None,
) -> None:
    """Rows of every batch are kept, marked `accepted` or not; a disturbed batch is run again."""
    calm = statistics.median(probe() for _ in range(50))
    for number, start in enumerate(range(0, len(items), size)):
        for attempt in range(RERUNS + 1):
            probes, rows = [], []
            for item in items[start : start + size]:
                probes.append(probe())
                rows.append(await one(item))
            ratio = statistics.median(probes) / calm
            accepted = ratio <= DISTURBED
            for row in rows:
                out.row(label, batch=number, attempt=attempt, accepted=accepted, **row)
            print(f"{label} batch {number} attempt {attempt}: processor x{ratio:.2f}", flush=True)
            if after is not None:
                await after(accepted)
            if accepted:
                break
        else:
            raise SystemExit(f"{label}: batch {number} disturbed {RERUNS + 1} times; stopped")


class Stages:
    """The app's own observer hook: seconds per retrieval step of the current question."""

    def __init__(self) -> None:
        self.now: Row = {}

    def stage_done(self, stage: str, seconds: float) -> None:
        self.now[stage] = seconds

    def retrieval_done(self, seconds: float) -> None:
        self.now["retrieval"] = seconds

    def rerank_fallback(self, reason: str) -> None:
        self.now["rerank_fallback"] = reason


class App:
    """The app's chat path without HTTP, sign-in and the rate limiter (the same in every arm)."""

    def __init__(self, reranker: bool) -> None:
        self.settings = Settings(reranker_provider="tei" if reranker else "none")
        s = self.settings
        self.engine = create_engine(s.database_url)
        self.stages, self.model_stats = Stages(), {}
        self.embedder = OllamaEmbedder(s.embedding_model, DIM, s.ollama_url)
        self.llm = OllamaLLM(s.llm_model, s.ollama_url, post=self._post)
        self.retriever = HybridRetriever(
            SqlChunkSearcher(async_sessionmaker(self.engine)),
            self.embedder,
            TeiReranker(s.reranker_url, s.rerank_timeout) if reranker else None,
            rerank_depth=s.rerank_depth,
            observer=self.stages,
        )
        self.key_settings: dict[str, object] = {
            "embedding_model": s.embedding_model,
            "reranker": s.reranker_provider,
            "rerank_depth": s.rerank_depth,
            "top_k": TOP_K,
        }

    def _post(self, url: str, payload: dict[str, Any]) -> Iterator[dict[str, Any]]:
        self.model_stats = {}
        for line in http_post(url, payload):
            if line.get("done"):
                self.model_stats = {
                    "prompt_tokens": line.get("prompt_eval_count"),
                    "prompt_s": line.get("prompt_eval_duration", 0) / 1e9,
                    "load_s": line.get("load_duration", 0) / 1e9,
                    "answer_tokens": line.get("eval_count"),
                }
            yield line

    async def book(self) -> Book:
        async with AsyncSession(self.engine, expire_on_commit=False) as session:
            return (await session.scalars(select(Book).where(Book.owner_id == OWNER))).one()

    async def ask(
        self, book: Book, question: str, store: cachelib.Store | None = None
    ) -> tuple[Row, list[RetrievedChunk], list[str], str | None]:
        """One request; seconds per step. `first` is the first answer token after the search."""
        self.stages.now = {}
        t0 = time.perf_counter()
        async with AsyncSession(self.engine) as session:
            jobs = await cachelib.latest_jobs(session, OWNER, [book.id])
        assert jobs is not None
        t1 = time.perf_counter()
        key = cached = None
        if store is not None:
            key = cachelib.cache_key(
                "search", owner=OWNER, jobs=jobs, settings=self.key_settings, wording=question
            )
            assert key is not None
            cached = await store.get(key)
        if cached is not None:
            chunks = cachelib.unpack_chunks(cached)
        else:
            async with asyncio.timeout(self.settings.retrieval_timeout):
                chunks = await self.retriever.retrieve(
                    [book.id], question, owner_id=OWNER, top_k=TOP_K
                )
            if store is not None and key is not None:
                await store.set(key, cachelib.pack_chunks(chunks))
        t2 = time.perf_counter()
        reason = abstain_reason(chunks, self.settings)
        events: list[str] = []
        first = None
        async for event in answer_events(self.llm, book, question, chunks, abstain=reason):
            if first is None and event.startswith("event: token\n"):
                first = time.perf_counter()
            events.append(event)
        t3 = time.perf_counter()
        row = {
            "jobs": t1 - t0,
            **self.stages.now,
            "until_answer": t2 - t1,
            "first": (first or t3) - t2,
            "ttft": (first or t3) - t0,
            "total": t3 - t0,
            "refused": reason,
            "hit": cached is not None,
            "failed": first is None or not events[-1].startswith("event: done\n"),
        }
        if reason is None:
            row |= {"model_total": t3 - t2, **self.model_stats}
        return row, chunks, events, key if cached is None else None

    async def model_alone(self, book: Book, question: str, chunks: list[RetrievedChunk]) -> Row:
        """The model's time for a question the app refuses without calling it."""
        started, first = time.perf_counter(), None
        async for _ in self.llm.stream(build_messages(question, book.title, chunks)):
            first = first or time.perf_counter() - started
        return {
            "refused_model_first": first,
            "refused_model_total": time.perf_counter() - started,
            **self.model_stats,
        }


def loaded_models(app: App) -> list[Row]:
    with urllib.request.urlopen(f"{app.settings.ollama_url}/api/ps", timeout=10) as reply:
        models = json.load(reply)["models"]
    return [{k: m[k] for k in ("name", "size", "size_vram")} for m in models]


def wait_for_reranker(url: str) -> None:
    for _ in range(300):
        try:
            with urllib.request.urlopen(f"{url}/health", timeout=2):
                return
        except OSError:
            time.sleep(1)
    raise SystemExit("the reranker did not start")


async def warm(app: App, book: Book) -> None:
    for q in questions("seen")[:5]:
        await app.ask(book, q["question"])


async def setup(out: Out) -> None:
    app = App(reranker=False)
    async with AsyncSession(app.engine) as session, session.begin():
        await session.execute(text("DELETE FROM books"))
        rows = read_jsonl("/chunks.jsonl")
        book = Book(id=uuid4(), owner_id=OWNER, title=rows[0]["book_title"])
        session.add(book)
        await session.flush()
        session.add(IngestionJob(book_id=book.id, status="succeeded"))
        for start in range(0, len(rows), 16):
            part = rows[start : start + 16]
            vectors = await app.embedder.embed([r["text"] for r in part])
            session.add_all(
                Chunk(
                    book_id=book.id,
                    ordinal=r["ordinal"],
                    text=r["text"],
                    section_path=r["section_path"],
                    embedding=v,
                )
                for r, v in zip(part, vectors, strict=True)
            )
    async with app.engine.connect() as conn:
        await conn.execution_options(isolation_level="AUTOCOMMIT")
        await conn.execute(text("VACUUM ANALYZE"))
        await conn.execute(text(cachelib.CREATE_TABLE))
        count = await conn.scalar(text("SELECT count(*) FROM chunks WHERE embedding IS NOT NULL"))
    out.row("setup", chunks=count)
    print("chunks", count)


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    return float(dot / (sum(x * x for x in a) * sum(y * y for y in b)) ** 0.5)


async def similar(out: Out) -> None:
    """Run 5. Writes the neighbours without their similarity, to be judged from the texts first."""
    app = App(reranker=False)
    seen = {q["source_id"]: q["question"] for q in questions("seen")}
    blind = {q["source_id"]: q["question"] for q in questions("blind")}
    hard = {q["source_id"]: q["question"] for q in read_jsonl(HERE / "hard_questions.jsonl")}
    if out.trial:
        keep = sorted(hard)[:8]
        seen, blind, hard = ({k: d[k] for k in keep} for d in (seen, blind, hard))
    vectors: dict[tuple[str, str], list[float]] = {}
    for name, group in (("seen", seen), ("blind", blind), ("hard", hard)):
        for source, question in group.items():
            [vectors[name, source]] = await app.embedder.embed([question])
    review = []
    for source, question in blind.items():
        me = vectors["blind", source]
        scores = {s: cosine(me, vectors["seen", s]) for s in seen}
        out.row("similar", pair="same", source=source, other=source, similarity=scores.pop(source))
        nearest = max(scores, key=scores.__getitem__)
        out.row(
            "similar", pair="ordinary", source=source, other=nearest, similarity=scores[nearest]
        )
        review.append(f"{source}\t{question}\t{nearest}\t{seen[nearest]}")
    for source in hard:
        value = cosine(vectors["hard", source], vectors["seen", source])
        out.row("similar", pair="hard", source=source, other=source, similarity=value)
    (out.private / "neighbours.tsv").write_text("\n".join(review) + "\n", encoding="utf-8")
    print(f"{len(blind)} same, {len(blind)} ordinary, {len(hard)} hard pairs")


async def steps(out: Out, reranker: bool) -> None:
    """Run 1: every step of a request, no cache."""
    app, arm = App(reranker), "reranker" if reranker else "plain"
    if reranker:
        wait_for_reranker(app.settings.reranker_url)
    book = await app.book()
    await warm(app, book)
    asked = questions("blind")[: 6 if out.trial else None]
    payloads: dict[str, Row] = {}

    async def one(q: Row) -> Row:
        row, chunks, events, _ = await app.ask(book, q["question"])
        if row["refused"] is not None:
            row |= await app.model_alone(book, q["question"], chunks)
        payloads[q["id"]] = {
            "id": q["id"],
            "search": cachelib.pack_chunks(chunks).decode(),
            "answer": json.dumps(events, ensure_ascii=False),
        }
        return {"arm": arm, "id": q["id"], **row}

    await in_batches(out, "steps", asked, BATCH, one)
    out.row("models", arm=arm, loaded=loaded_models(app))
    (out.private / f"payloads-{arm}.jsonl").write_text(
        "\n".join(json.dumps(p, ensure_ascii=False) for p in payloads.values()), encoding="utf-8"
    )


async def stores(out: Out) -> None:
    """Run 2: read, miss and write per store and kind, with values of the real size and content.
    A read includes turning the bytes back into what the app needs."""
    app = App(reranker=False)
    redis = Redis.from_url(os.environ["REDIS_URL"])
    entries, ops = (200, 60) if out.trial else (10_000, 1_000)
    payloads = read_jsonl(out.private / "payloads-plain.jsonl")
    vectors = await app.embedder.embed([q["question"] for q in questions("blind")[:32]])
    kinds: dict[str, tuple[list[bytes], Callable[[bytes], object]]] = {
        "vector": ([array("f", v).tobytes() for v in vectors], lambda b: array("f", b).tolist()),
        "search": ([p["search"].encode() for p in payloads], cachelib.unpack_chunks),
        "answer": ([p["answer"].encode() for p in payloads], cachelib.unpack_events),
    }

    async def measure(kind: str, values: list[bytes], unpack: Callable[[bytes], object]) -> None:
        await redis.flushdb()
        async with app.engine.begin() as conn:
            await conn.execute(text("TRUNCATE cache_items"))
        memory = cachelib.MemoryStore(2 * entries)  # room for the writes: nothing is evicted
        plain: dict[str, cachelib.Store] = {
            "memory": memory,
            "postgres": cachelib.PostgresStore(app.engine),
            "redis": cachelib.RedisStore(redis),
        }
        used_before = (await redis.info("memory"))["used_memory"]
        size: dict[str, float] = {}
        for name, store in plain.items():
            if name == "memory":
                tracemalloc.start()
            for i in range(entries):
                # A copy: the same bytes object under many keys would count only once.
                await store.set(f"cache:{kind}:{i:064d}", bytes(bytearray(values[i % len(values)])))
            if name == "memory":
                size[name] = tracemalloc.get_traced_memory()[0] / entries
                tracemalloc.stop()
        size["redis"] = ((await redis.info("memory"))["used_memory"] - used_before) / entries
        async with app.engine.connect() as conn:
            await conn.execution_options(isolation_level="AUTOCOMMIT")
            await conn.execute(text("VACUUM ANALYZE cache_items"))
            total = await conn.scalar(text("SELECT pg_total_relation_size('cache_items')"))
        size["postgres"] = int(total or 0) / entries
        for name, per_entry in size.items():
            out.row(
                "store_size",
                kind=kind,
                store=name,
                entries=entries,
                value_bytes=statistics.mean(len(values[i % len(values)]) for i in range(entries)),
                bytes_per_entry=per_entry,
            )
        bounded = {name: cachelib.BoundedStore(s) for name, s in plain.items()}
        order = random.Random(513)

        async def one(i: int) -> Row:
            # All three stores in every round, so a disturbance hits them alike.
            result: Row = {"kind": kind}
            for name, store in order.sample(list(bounded.items()), len(bounded)):
                old, new = order.randrange(entries), uuid4().hex.rjust(64, "x")
                started = time.perf_counter()
                value = await store.get(f"cache:{kind}:{old:064d}")
                if value is not None:
                    unpack(value)
                read = time.perf_counter()
                missed = await store.get(f"cache:{kind}:{new}")
                miss = time.perf_counter()
                await store.set(f"cache:{kind}:{new}", values[i % len(values)])
                wrote = time.perf_counter()
                assert missed is None
                result[name] = {
                    "found": value is not None,
                    "read": read - started,
                    "miss": miss - read,
                    "write": wrote - miss,
                }
            return result

        await in_batches(out, "stores", range(ops), 100, one)
        out.row("store_failures", kind=kind, **{n: s.failures for n, s in bounded.items()})

    for kind, (values, unpack) in kinds.items():
        await measure(kind, values, unpack)
    await redis.aclose()


async def replay(out: Out) -> None:
    """Run 4: real requests with the search-result cache in Redis and the reranker on."""
    app = App(reranker=True)
    wait_for_reranker(app.settings.reranker_url)
    book = await app.book()
    await warm(app, book)
    redis = Redis.from_url(os.environ["REDIS_URL"])
    await redis.flushdb()
    store = cachelib.BoundedStore(cachelib.RedisStore(redis))
    asked = questions("blind")[: 6 if out.trial else None]
    n = 8 if out.trial else 200
    plan = traffic(n, 0.3, random.Random(513))
    # "New" must really be new here, so the wordings are drawn without replacement.
    wordings = random.Random(513).sample(asked, 1 + max(who for who, _ in plan))
    written: list[str] = []

    async def one(item: tuple[int, bool]) -> Row:
        who, repeat = item
        row, _, _, key = await app.ask(book, wordings[who]["question"], store)
        if key is not None:
            written.append(key)
        return {"id": wordings[who]["id"], "repeat": repeat, **row}

    async def after(accepted: bool) -> None:
        # A batch that runs again must find the store as it was.
        if written and not accepted:
            await redis.delete(*written)
        written.clear()

    await in_batches(out, "replay", plan, BATCH, one, after)
    out.row("models", arm="replay", loaded=loaded_models(app), store_failures=store.failures)
    await redis.aclose()


PARTS: dict[str, Callable[[Out], Awaitable[None]]] = {
    "setup": setup,
    "similar": similar,
    "steps-plain": lambda out: steps(out, False),
    "steps-reranker": lambda out: steps(out, True),
    "stores": stores,
    "replay": replay,
}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("part", choices=PARTS)
    parser.add_argument("--trial", action="store_true")
    args = parser.parse_args()
    asyncio.run(PARTS[args.part](Out(args.trial)))  # type: ignore[arg-type]


if __name__ == "__main__":
    main()
