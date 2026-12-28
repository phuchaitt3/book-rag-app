"""The speed, memory and same-chunks limits of PREREG-618.md, one size per run, on Kaggle.

Everything that PREREG-618.md keeps from PREREG-561.md is imported from `qdrant-ships/ships.py`.
Different here: one collection with the chunks' words, each case measured with keyword search in
Postgres and in Qdrant (vector search in Qdrant for both), in turns.

Run: python speed.py --steps 875 --seed 618 --tag full-1m-a --qdrant-bin /tmp/qdrant/qdrant
"""

from __future__ import annotations

import asyncio
import os
import re
import time
from dataclasses import dataclass, replace
from functools import partial
from itertools import pairwise
from pathlib import Path

import bench
import compare
import programs
import ships
from bench import say
from bench_lib import JUDGED_CASES, MID_BOOKS
from compare_lib import split_held
from driver import Drivers, make_engine
from processors import halves
from programs import QDRANT_URL, start_redis
from qdrant_arm import QdrantServer
from screen import parser, start

from book_rag_api.retrieval import QdrantChunkSearcher
from book_rag_api.vector_index import KEYWORD_COLLECTION, VectorIndex

STORES = ("postgres", "qdrant")  # where the keywords are searched
# A real book, data/vsl.pdf: 87,467 pairs of adjacent words in 392 chunks, 48,160 of them different.
BOOK_CHUNKS = 392
BOOK_PAIRS = {"pairs": 87467, "different": 48160}

# The app's code, pointed at the collection that holds the words.
os.environ["KEYWORD_STORE"] = programs.ENV["KEYWORD_STORE"] = "qdrant"
WordsIndex = partial(VectorIndex, keywords=True)


class KilledWordsIndex(ships.KilledIndex):
    def __init__(self, server: QdrantServer, last: int, kill_after_s: float) -> None:
        VectorIndex.__init__(self, QDRANT_URL, keywords=True)
        self.server, self.last, self.writes = server, last, 0
        self.kill_after_s = kill_after_s


ships.COLLECTION = KEYWORD_COLLECTION
ships.VectorIndex = WordsIndex
ships.KilledIndex = KilledWordsIndex


@dataclass
class Test(ships.Test):
    async def compare_ids(self, moment: str) -> dict:
        row = await super().compare_ids(moment)
        from qdrant_client import models

        no_words = models.IsEmptyCondition(is_empty=models.PayloadField(key="words"))
        missing = await self.client.count(
            KEYWORD_COLLECTION, count_filter=models.Filter(must=[no_words]), exact=True
        )
        row["points_without_words"] = missing.count
        say("words", moment, missing.count)
        self.save()
        return row


def qdrant_memory(server: QdrantServer) -> dict[str, int]:
    """Bytes of the Qdrant process: the highest so far (`VmHWM`) and its own now (`RssAnon`)."""
    return programs._memory(server.process.pid)


async def low_memory_collection() -> None:
    """The second try of trial 3: one index is built at a time, and the text index stays on disk.
    The app creates only what is missing, so it keeps both."""
    from qdrant_client import AsyncQdrantClient, models

    plain = VectorIndex(QDRANT_URL, KEYWORD_COLLECTION)
    await plain.ensure()
    await plain.aclose()
    client = AsyncQdrantClient(url=QDRANT_URL.replace("6334", "6333"), timeout=120)
    await client.update_collection(
        KEYWORD_COLLECTION,
        optimizers_config=models.OptimizersConfigDiff(max_optimization_threads=1),
    )
    await client.create_payload_index(
        KEYWORD_COLLECTION,
        "words",
        field_schema=models.TextIndexParams(
            type=models.TextIndexType.TEXT,
            tokenizer=models.TokenizerType.WHITESPACE,
            lowercase=False,
            scoring=models.TextScoringParams(type=models.TextScoringType.BM25),
            memory="cold",
        ),
        wait=True,
    )
    await client.close()


async def word_pairs() -> dict:
    """Trial 4: pairs of adjacent words in the test data, at the size of the real book and in up to
    20,000 chunks."""
    conn = await compare.connect()
    try:
        texts = [r["text"] for r in await conn.fetch("SELECT text FROM chunks LIMIT 20000")]
    finally:
        await conn.close()
    out: dict = {"real_book": {"chunks": BOOK_CHUNKS, **BOOK_PAIRS}}
    for n in (BOOK_CHUNKS, len(texts)):
        total, different = 0, set()
        for text in texts[:n]:
            words = re.findall(r"\w+", text.lower())
            total += max(len(words) - 1, 0)
            different.update(pairwise(words))
        out[f"first {n} chunks"] = {"pairs": total, "different": len(different)}
    say("pairs", out)
    return out


def storage_files(folder: Path) -> list[Path]:
    return [p for p in Path(folder).rglob("*") if p.is_file()]


async def keyword_disk(t: Test) -> dict:
    conn = await compare.connect()
    try:
        postgres = await conn.fetchval("SELECT pg_relation_size('ix_chunks_bm25')")
    finally:
        await conn.close()
    files = await asyncio.to_thread(storage_files, t.server.storage)
    # index folders are named like <id>-words-text; the collection itself is chunks_words
    words = [p for p in files if any("-words-" in part for part in p.parts)]
    return {
        "postgres_index_bytes": postgres,
        "qdrant_index_bytes": sum(p.stat().st_size for p in words),
        "qdrant_index_files": len(words),
        "qdrant_storage_bytes": sum(p.stat().st_size for p in files),
    }


async def segments(t: Test) -> int:
    return (await t.client.get_collection(KEYWORD_COLLECTION)).segments_count


async def fill(t: Test) -> None:
    if t.r.st.args.low_memory:
        await low_memory_collection()
    try:
        await ships.fill(t)
    except Exception:
        # Stopped for lack of memory (limit 5) or something else: the exit code tells which.
        t.res["qdrant_exit_code"] = t.server.process.poll()
        t.save()
        raise
    t.res["qdrant_after_fill"] = qdrant_memory(t.server)
    t.res["segments_after_fill"] = await segments(t)
    t.res["keyword_disk"] = await keyword_disk(t)
    t.res["word_pairs"] = await word_pairs()
    say("after fill", t.res["qdrant_after_fill"], t.res["keyword_disk"])
    t.save()


async def searches(t: Test, step: str) -> None:
    """Cases A to C, each with both keyword searches one after the other; which one goes first
    changes from case to case, and between the two seeds."""
    a = t.r.st.args
    t.res.update({store: {"cases": {}, "rates": {}} for store in STORES})
    under_load = t.res["checks"]["under_load"] = {store: {} for store in STORES}
    for number, case in enumerate(JUDGED_CASES):
        turn = (number + int(a.seed)) % 2
        for store in STORES[turn:] + STORES[:turn]:

            async def one_check(case: str, store: str = store) -> None:
                began = time.time()
                await asyncio.sleep(a.seconds / 2)
                row = await t.check()
                row["after_s"] = round(row.pop("started") - began, 1)
                under_load[store][case] = row

            arm = f"app-{store}"
            index = VectorIndex(QDRANT_URL, KEYWORD_COLLECTION, keywords=store == "qdrant")
            drivers = Drivers(t.r.sender_cpus, arm, None, KEYWORD_COLLECTION, a.sender_overflow)
            res: dict = {}
            compare.JUDGED_CASES = (case,)
            try:
                searcher = QdrantChunkSearcher(t.r.sessions, index)
                await compare.judged_cases(
                    t.r,
                    arm,
                    searcher,
                    drivers,
                    compare.qdrant_paths,
                    t.n_books,
                    step,
                    res,
                    one_check,
                )
            finally:
                compare.JUDGED_CASES = JUDGED_CASES
                drivers.close()
                await index.aclose()
                for key in res:
                    t.res[store][key].update(res[key])
                t.save()


async def restarted(t: Test) -> None:
    await t.client.close()
    t.server.stop()
    t.res["restart_s"] = t.server.start()
    t.connect_qdrant()
    t.res["segments_at_end"] = await segments(t)
    t.res["qdrant_after_restart"] = qdrant_memory(t.server)
    say("after restart", t.res["qdrant_after_restart"])


async def run(st: bench.State) -> None:
    from sqlalchemy.ext.asyncio import async_sessionmaker

    a = st.args
    st.results["versions"] = {name: ships.version(name) for name in ships.PACKAGES}
    st.results["qdrant"] = bench.sh(f"{a.qdrant_bin} --version")
    senders, stores = halves()
    st.results["processors"] = {"senders": sorted(senders), "stores": sorted(stores)}
    n_books = MID_BOOKS + 1 + a.steps
    books, corpus, added_vec, added_text = compare.load_corpus(st, a.steps)
    tuning, measured = split_held(corpus.held_by_book, compare.TUNING_PER_BOOK)
    engine = make_engine(30, 60)
    r = compare.Run(
        st,
        replace(corpus, held_by_book=measured),
        replace(corpus, held_by_book=tuning),
        added_vec,
        added_text,
        books,
        async_sessionmaker(engine, expire_on_commit=False),
        engine,
        senders,
        stores,
    )
    step = str(books[n_books - 1].end)
    res: dict = {"books": n_books, "chunks": int(step), "ids": {}, "checks": {}}
    st.results["steps"] = {step: res}
    res["load"] = {**await ships.load(st, corpus, books), **await compare.fresh_postgres(r)}

    out = Path(a.out)
    redis = start_redis()
    server = QdrantServer(a.qdrant_bin, a.qdrant_root, out / f"qdrant-{a.tag}.log")
    server.wipe()
    server.start()
    t = Test(r, server, out / f"check-{a.tag}.log", res, n_books)
    parts = [fill]
    if not a.fill_only:
        parts += [
            lambda t: searches(t, step),
            ships.added_books,
            ships.damage,
            ships.crash,
            restarted,
        ]
    try:
        for part in parts:
            bench.guard(st)
            await part(t)
        res["memory_after"] = compare.memory(r, a.qdrant_root)
    finally:
        await t.client.close()
        server.stop()
        redis.terminate()
        await engine.dispose()


if __name__ == "__main__":
    bench.ALEMBIC_INI = ships.REPO / "apps" / "api" / "alembic.ini"
    p = parser(max_hours=7)
    p.set_defaults(n_queries=200)
    p.add_argument("--seconds", type=float, default=300, help="length of the run at 5/s, per case")
    p.add_argument("--rate-seconds", type=float, default=30)
    p.add_argument("--qps", type=float, default=ships.BASE_QPS)
    p.add_argument("--seed", default="618")
    p.add_argument("--sender-overflow", type=int, default=0)
    p.add_argument("--qdrant-bin", required=True)
    p.add_argument("--qdrant-root", default="/tmp/qdrant-data")
    p.add_argument("--no-setup", action="store_true", help="Postgres is already running")
    p.add_argument("--fill-only", action="store_true", help="trial 3: load, fill and stop")
    p.add_argument("--low-memory", action="store_true", help="trial 3, second try")
    start(p.parse_args(), run)
