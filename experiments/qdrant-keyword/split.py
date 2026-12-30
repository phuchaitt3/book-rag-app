"""Is Qdrant's limit of 4,999 chunks why keyword search is costly in large chats, and does splitting
the search fix it? Plan and rule: PREREG-645.md.

    uv run --with pyarrow --with huggingface_hub python split.py data DIR [--chunks N]
    uv run python split.py run DIR OUT.json [--smoke]

`run` needs an empty Qdrant 1.21.0 in a container named by --container, with its ports 6333 and
6334 at --http and --grpc. Every block is written to OUT.json as it ends.
"""

import argparse
import asyncio
import itertools
import json
import platform
import random
import re
import subprocess
import time
import urllib.request
from collections import Counter
from pathlib import Path
from statistics import median
from uuid import UUID

from qdrant_client import AsyncQdrantClient, models

from book_rag_api.vector_index import BOOK_ID, WORDS, WORDS_INDEX, _of_books

DATASET = "datasets/CohereLabs/wikipedia-2023-11-embed-multilingual-v3"
REVISION = "ade45fb52bd549f5e8c065636fe4160a43c2af36"
MIN_CHARS = 200
K = 30
LIMIT = 4_999  # Qdrant 1.21.0, MAX_LISTED_POINTS
MID, SMALL, SMALL_BOOKS, HELD = 2_500, 1_000, 75, 20
SHAPES = {"one": 1, "four": 4}  # collection -> number of segments asked for
UPLOAD, AT_ONCE = 500, 4


def say(*a: object) -> None:
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def docker(*args: str) -> str:
    return subprocess.run(
        ["docker", *args], capture_output=True, text=True, check=True
    ).stdout.strip()


def fetch(folder: Path, chunks: int) -> None:
    """The texts of the #618 runs: the first passages of 200 characters or more, dataset order."""
    import pyarrow.compute as pc
    import pyarrow.parquet as pq
    from huggingface_hub import HfFileSystem

    fs, texts = HfFileSystem(), []
    need = chunks + (SMALL_BOOKS + 10) * HELD
    for path in sorted(fs.glob(f"{DATASET}@{REVISION}/vi/*.parquet")):
        with fs.open(path) as f:
            column = pq.read_table(f, columns=["text"])["text"]
        texts += column.filter(pc.greater_equal(pc.utf8_length(column), MIN_CHARS)).to_pylist()
        say(len(texts), "texts")
        if len(texts) >= need:
            break
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "texts.json").write_text(json.dumps(texts[:need]), encoding="utf-8")


def search_words(text: str) -> list[str]:
    """Close to the app's SQL (migrations 0009, 0012): each word and each pair of neighbours."""
    words = re.findall(r"\w+", text.lower())
    return words + [f"{a}qxq{b}" for a, b in itertools.pairwise(words)]


class Library:
    """One big book, ten of 2,500 chunks, 75 of 1,000. The held-back texts give the questions."""

    def __init__(self, folder: Path, scale: int, *, count_words: bool = True) -> None:
        texts = json.loads((folder / "texts.json").read_text(encoding="utf-8"))
        mid, small = MID // scale, SMALL // scale
        others = [mid] * 10 + [small] * SMALL_BOOKS
        total = (len(texts) - len(others) * HELD) // scale
        self.sizes = [total - sum(others), *others]
        self.mid = list(range(1, 11))
        self.small = list(range(11, 11 + SMALL_BOOKS))
        self.words: list[tuple[int, str]] = []
        self.held: dict[int, list[str]] = {}
        self.df: Counter[str] = Counter()
        rest = iter(texts)
        for book, size in enumerate(self.sizes):
            for _ in range(size):
                found = search_words(next(rest))
                if count_words:  # only `postings` needs it; at 1 million chunks it is large
                    self.df.update(set(found))
                self.words.append((book, " ".join(found)))
            if book:
                self.held[book] = [next(rest) for _ in range(HELD)]

    def question(self, books: list[int], rng: random.Random) -> list[str]:
        text = rng.choice(self.held[rng.choice(books)])
        return sorted(set(search_words(" ".join(text.split()[:10]))))

    def postings(self, words: list[str]) -> float:
        """Average number of chunks per word: Qdrant's limit when it is below 4,999."""
        return sum(self.df[w] for w in words) / len(words)


def uid(book: int) -> UUID:
    return UUID(int=(2 << 100) + book)


class Bench:
    # What `builds.py --others` changes to be like the Kaggle runs.
    size, hnsw, words_index = 4, None, WORDS_INDEX

    def __init__(self, args: argparse.Namespace, library: Library, limit: int) -> None:
        self.args, self.lib, self.limit = args, library, limit
        self.client = AsyncQdrantClient(
            host="127.0.0.1", grpc_port=args.grpc, prefer_grpc=True, https=False,
            check_compatibility=False, timeout=600,
        )  # fmt: skip

    def cpu_ms(self) -> float:
        out = docker("exec", self.args.container, "cat", "/sys/fs/cgroup/cpu.stat")
        return int(re.search(r"usage_usec (\d+)", out)[1]) / 1000

    async def fill(self, name: str, segments: int) -> dict:
        t, c = time.perf_counter(), self.client
        await c.delete_collection(name)
        await c.create_collection(
            name,
            vectors_config=models.VectorParams(size=self.size, distance=models.Distance.DOT),
            hnsw_config=self.hnsw,
            optimizers_config=models.OptimizersConfigDiff(
                default_segment_number=segments, indexing_threshold=0, max_segment_size=10_000_000
            ),
        )
        book_index = models.KeywordIndexParams(type=models.KeywordIndexType.KEYWORD, is_tenant=True)
        await c.create_payload_index(name, BOOK_ID, field_schema=book_index, wait=True)
        await c.create_payload_index(name, WORDS, field_schema=self.words_index, wait=True)
        starts = iter(range(0, len(self.lib.words), UPLOAD))
        rng = random.Random(1)

        async def worker() -> None:
            for s in starts:
                part = self.lib.words[s : s + UPLOAD]
                await c.upsert(
                    name,
                    points=models.Batch(
                        ids=list(range(s, s + len(part))),
                        vectors=[[rng.random() for _ in range(self.size)] for _ in part],
                        payloads=[{BOOK_ID: str(uid(b)), WORDS: w} for b, w in part],
                    ),
                    wait=True,
                )

        async with asyncio.TaskGroup() as group:
            for _ in range(AT_ONCE):
                group.create_task(worker())
        filled = time.perf_counter() - t
        # Finished, read-only segments need a vector index: ask for one at any size. With several
        # segments, allow two more, or Qdrant merges some to make room for the new writable one.
        await c.update_collection(
            name,
            optimizers_config=models.OptimizersConfigDiff(
                indexing_threshold=1, default_segment_number=segments + 2 if segments > 1 else 1
            ),
        )
        calm = 0
        while calm < 5:
            await asyncio.sleep(1)
            info = await c.get_collection(name)
            calm = calm + 1 if info.status == models.CollectionStatus.GREEN else 0
        return {
            "fill_s": round(filled),
            "index_s": round(time.perf_counter() - t - filled),
            "segments": self.segments(name),
        }

    def segments(self, name: str) -> list[dict]:
        url = f"http://127.0.0.1:{self.args.http}/telemetry?details_level=6"
        with urllib.request.urlopen(url, timeout=60) as r:
            collections = json.load(r)["result"]["collections"]["collections"]
        (found,) = [c for c in collections if c["id"] == name]
        infos = [s["info"] for sh in found["shards"] for s in sh["local"]["segments"]]
        return [
            {"chunks": i["num_points"], "type": i["segment_type"], "writable": i["is_appendable"]}
            for i in infos
        ]

    def request(self, books: list[int], words: list[str]) -> models.QueryRequest:
        return models.QueryRequest(
            query=models.TextQuery(text=" ".join(words)), using=WORDS,
            filter=_of_books([uid(b) for b in books]), limit=K, with_payload=False,
        )  # fmt: skip

    async def counts(self, name: str, books: list[int]) -> dict[int, int]:
        ids = {str(uid(b)): b for b in books}
        answer = await self.client.facet(
            name, BOOK_ID, facet_filter=_of_books([uid(b) for b in books]), limit=len(books),
            exact=False,
        )  # fmt: skip
        return {ids[str(h.value)]: h.count for h in answer.hits}

    async def today(self, name: str, books: list[int], words: list[str]) -> list:
        (answer,) = await self.client.query_batch_points(name, [self.request(books, words)])
        return [(p.id, p.score) for p in answer.points]

    async def split(self, name: str, books: list[int], words: list[str]) -> list:
        """The number of chunks per book is asked first, as the app would have to."""
        groups: list[tuple[int, list[int]]] = []
        for book, n in sorted((await self.counts(name, books)).items(), key=lambda x: -x[1]):
            for i, (size, group) in enumerate(groups):
                if size + n <= self.limit:
                    groups[i] = (size + n, [*group, book])
                    break
            else:
                groups.append((n, [book]))
        answers = await self.client.query_batch_points(
            name, [self.request(group, words) for _, group in groups]
        )
        points = [(p.id, p.score) for a in answers for p in a.points]
        return sorted(points, key=lambda p: -p[1])[:K]

    async def block(self, name: str, way: str, specs: list) -> tuple[dict, list]:
        before, start = self.cpu_ms(), time.perf_counter()
        overhead = self.cpu_ms() - before  # of reading the counter once
        before, found, times = self.cpu_ms(), [], []
        for books, words in specs:
            t = time.perf_counter()
            found.append(await getattr(self, way)(name, books, words))
            times.append((time.perf_counter() - t) * 1000)
        used = self.cpu_ms() - before - overhead
        row = {
            "searches": len(specs),
            "cpu_ms": round(used / len(specs), 2),
            "median_ms": round(median(times), 2),
            "seconds": round(time.perf_counter() - start, 1),
        }
        return row, found


def same(a: list, b: list) -> bool:
    """The same scores, and the same chunks but for those that tie with the last one."""
    if len(a) != len(b):
        return False
    if any(abs(x[1] - y[1]) > 1e-4 for x, y in zip(a, b, strict=True)):
        return False
    if len(a) < K:
        return {i for i, _ in a} == {i for i, _ in b}
    last = a[-1][1] + 1e-4
    return {i for i, s in a if s > last} == {i for i, s in b if s > last}


async def run(args: argparse.Namespace) -> None:
    scale, n = (10, 10) if args.smoke else (1, 200)
    limit = LIMIT // scale
    lib = Library(args.folder, scale)
    say("library ready:", len(lib.words), "chunks")
    b = Bench(args, lib, limit)
    out: dict = {
        "smoke": args.smoke,
        "machine": {
            "name": "laptop",
            "processor": platform.processor(),
            "state": args.state,
            "docker": docker("info", "--format", "{{.NCPU}} processors, {{.MemTotal}} bytes"),
        },
        "limit": limit, "chunks": len(lib.words), "big_book": lib.sizes[0],
        "shapes": {}, "blocks": [], "same": [],
    }  # fmt: skip

    def save() -> None:
        args.out.write_text(json.dumps(out, indent=1), encoding="utf-8")

    for name, segments in SHAPES.items():
        out["shapes"][name] = await b.fill(name, segments)
        say(name, out["shapes"][name])
        save()

    def specs(case: str, seed: int, common: bool = False) -> list:
        rng, rows = random.Random(seed), []
        while len(rows) < n:
            books = lib.mid if case == "C" else rng.sample(lib.small, 6 if common else 10)
            # For the cause, a question about a book that is in all four sizes.
            words = lib.question(books[:3] if common else books, rng)
            if not common or lib.postings(words) > limit + 1:
                rows.append((books, words))
        return rows

    warm = specs("B", 99)[:100]
    for name in SHAPES:
        await b.block(name, "today", warm)
        await b.block(name, "split", warm)

    for turn in (1, 2):
        cause = specs("B", 10 * turn, common=True)
        fix = {case: specs(case, 10 * turn + i) for i, case in enumerate("BC", 1)}
        cells = [("one", "cause", "today", k) for k in (3, 4, 5, 6)]
        cells += [
            (s, c, way, 0) for s in SHAPES for c in "CB" for way in ("today", "split", "counts")
        ]
        found = {}
        for name, case, way, k in cells if turn == 1 else cells[::-1]:
            these = [(bs[:k], w) for bs, w in cause] if case == "cause" else fix[case]
            if way == "counts":
                before, t = b.cpu_ms(), b.cpu_ms()
                got = [await b.counts(name, bs) for bs, _ in these]
                used = b.cpu_ms() - t - (t - before)
                right = sum(g == {x: lib.sizes[x] for x in bs}
                            for g, (bs, _) in zip(got, these, strict=True))  # fmt: skip
                row = {"searches": n, "cpu_ms": round(used / n, 2), "exactly_right": right}
            else:
                row, found[name, case, way] = await b.block(name, way, these)
            row = {"turn": turn, "shape": name, "case": case, "way": way, "books": k or 10} | row
            if way != "counts":
                row["share_common_words"] = round(
                    sum(lib.postings(w) > limit + 1 for _, w in these) / n, 3
                )
            out["blocks"].append(row)
            say(row)
            save()
        for name in SHAPES:
            for case in "BC":
                pairs = zip(found[name, case, "today"], found[name, case, "split"], strict=True)
                equal = [same(x, y) for x, y in pairs]
                row = {"turn": turn, "shape": name, "case": case, "same": sum(equal), "of": n}
                out["same"].append(row)
                say(row)
        save()
    # Still the same segments as before the searches?
    for name in SHAPES:
        out["shapes"][name]["segments_after"] = b.segments(name)
    out["finished"] = True
    save()
    await b.client.close()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="step", required=True)
    d = sub.add_parser("data")
    d.add_argument("folder", type=Path)
    d.add_argument("--chunks", type=int, default=200_000)
    r = sub.add_parser("run")
    r.add_argument("folder", type=Path)
    r.add_argument("out", type=Path)
    r.add_argument("--smoke", action="store_true", help="20,000 chunks, 10 searches a block")
    r.add_argument("--container", default="kw645-qdrant")
    r.add_argument("--http", type=int, default=6433)
    r.add_argument("--grpc", type=int, default=6434)
    r.add_argument("--state", default="", help="the laptop's speed settings, read before the run")
    a = p.parse_args()
    if a.step == "data":
        fetch(a.folder, a.chunks)
    else:
        asyncio.run(run(a))
