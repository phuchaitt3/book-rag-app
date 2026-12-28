"""Check 3 of #618: does a book filter make Qdrant's ranked keyword search cheaper as it should?

Made-up words, server time only, no other load. It compares versions and library sizes on one
machine and is not a result for the app.

  uv run --no-project --with numpy python check_filter.py load URL...
  uv run --no-project --with numpy python check_filter.py time OUT URL...
"""

import json
import platform
import statistics
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from check_terms import call

WORDS = 120  # per chunk. No word pairs: made-up ones are nearly all unique and filled 3 GB
VOCABULARY = 50_000
SIZES = {"s50": 50_000, "s200": 200_000}
SEARCHES = 100
# books: 0-9 have 1,000 chunks, 10-19 have 2,500, 20-29 have 5,000 (large library only)
CASES = {
    "one_of_1000": range(1),
    "ten_of_1000": range(10),
    "ten_of_2500": range(10, 20),
    "ten_of_5000": range(20, 30),
    "no_filter": None,
}


def books_of(size: int) -> list[int]:
    plan = [(b, 1000) for b in range(10)] + [(b, 2500) for b in range(10, 20)]
    if size >= 200_000:
        plan += [(b, 5000) for b in range(20, 30)]
    left = size - sum(n for _, n in plan)
    plan += [(100 + k, 1000) for k in range(left // 1000)]
    return [b for b, n in plan for _ in range(n)]


def words(rng: np.random.Generator, n: int) -> np.ndarray:
    chance = 1 / np.arange(1, VOCABULARY + 1)
    return rng.choice(VOCABULARY, size=(n, WORDS), p=chance / chance.sum())


def terms(row: list[int]) -> str:
    return " ".join(map(str, row))


def load(urls: list[str]) -> None:
    for name, size in SIZES.items():
        for url in urls:
            call(url, "DELETE", f"/collections/{name}")
            call(
                url,
                "PUT",
                f"/collections/{name}",
                {
                    # Tiny vectors, and a low threshold so that segments are finished as they are
                    # in the app, whose vectors pass the usual threshold.
                    "vectors": {"size": 4, "distance": "Cosine"},
                    "hnsw_config": {"m": 4, "ef_construct": 8},
                    "optimizers_config": {"default_segment_number": 4, "indexing_threshold": 100},
                },
            )
            for field, schema in (
                ("book_id", {"type": "keyword", "is_tenant": True}),
                (
                    "terms",
                    {
                        "type": "text",
                        "tokenizer": "whitespace",
                        "lowercase": False,
                        "scoring": {"type": "bm25"},
                    },
                ),
            ):
                call(
                    url,
                    "PUT",
                    f"/collections/{name}/index?wait=true",
                    {"field_name": field, "field_schema": schema},
                )
        book = books_of(size)
        order = np.random.default_rng(618).permutation(
            size
        )  # books arrive mixed, so every segment holds part of each
        with ThreadPoolExecutor(4) as pool:
            for start in range(0, size, 1000):
                rows = words(np.random.default_rng([618, start]), 1000).tolist()
                points = [
                    {
                        "id": int(i),
                        "vector": [1.0, i % 7, i % 11, i % 13],
                        "payload": {"book_id": str(book[i]), "terms": terms(row)},
                    }
                    for i, row in zip(order[start : start + 1000].tolist(), rows, strict=True)
                ]

                def put(url: str, name: str = name, points: list = points) -> None:
                    path = f"/collections/{name}/points?wait=true"
                    call(url, "PUT", path, {"points": points})

                list(pool.map(put, urls))


def hardware() -> dict:
    info = subprocess.run(
        ["docker", "info", "--format", "{{.NCPU}} processors, {{.MemTotal}} bytes in Docker"],
        capture_output=True,
        text=True,
        check=True,
    )
    return {
        "processor": platform.processor(),
        "system": platform.platform(),
        "docker": info.stdout.strip(),
        "container_limits": "4 processors, 1700 MB each",
        "state": "laptop, night mode: processor at most 99% (no turbo)",
    }


def measure(out: Path, urls: list[str]) -> None:
    result = []
    for url in urls:
        version = call(url, "GET", "/")["version"]
        for name, size in SIZES.items():
            while True:
                info = call(url, "GET", f"/collections/{name}")["result"]
                if info["status"] == "green":
                    break
                time.sleep(1)
            row = {
                "version": version,
                "chunks": size,
                "indexed": info["indexed_vectors_count"],
                "segments": info["segments_count"],
            }
            for case, books in CASES.items():
                if books is not None and max(books) >= 20 and size < 200_000:
                    continue
                took = []
                for k, spoken in enumerate(words(np.random.default_rng(7), SEARCHES + 10).tolist()):
                    body: dict = {
                        "query": {"text": terms(spoken[:12])},
                        "using": "terms",
                        "limit": 30,
                    }
                    if books is not None:
                        chosen = [str(b) for b in books]
                        body["filter"] = {"must": [{"key": "book_id", "match": {"any": chosen}}]}
                    answer = call(url, "POST", f"/collections/{name}/points/query", body)
                    if k >= 10:
                        took.append(answer["time"] * 1000)
                took.sort()
                row[case] = [round(statistics.median(took), 2), round(took[94], 2)]
            result.append(row)
            print(json.dumps(row))
    out.write_text(
        json.dumps({"hardware": hardware(), "ms": "[median, p95]", "rows": result}, indent=1) + "\n"
    )


if __name__ == "__main__":
    if sys.argv[1] == "load":
        load(sys.argv[2:])
    else:
        measure(Path(sys.argv[2]), sys.argv[3:])
