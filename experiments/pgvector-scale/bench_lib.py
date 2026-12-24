"""Pure helpers of the pgvector scale test (#418): book layout, percentiles and recall.

No database and no network here, so the unit tests run in CI. numpy is imported inside the
functions that need it (it is not a dependency of the repository, only of the Kaggle kernel).
`bench.py` does the rest.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import numpy as np

K = 30  # the app's candidate count per search leg
TIE_EPS = 1e-5  # a returned chunk scoring this close to the K-th best counts as a hit
BIG_FACTOR = 100  # the one big book is this many times a normal book
MID_FACTOR = 2.5  # the ten mid books
MID_BOOKS = 10
HELD_MID = 20  # held-back rows per mid book
HELD_BIG = 200  # held-back rows of the big book (case D draws its queries from them)
MAX_WORD_BYTES = 1000  # two such words and a space stay under Postgres's limit of 2,046
P99_MIN_CALLS = 1000  # under this, p99 rests on a handful of calls and is not reported

# The targets of PREREG-418.md, for each of the cases A, B and C
MIN_RECALL = 0.95
MAX_P95_MS = 300.0
JUDGED_CASES = ("A", "B", "C")


def cpu_info(text: str | None = None) -> dict[str, str | int | None]:
    """Processor model and physical core count, from /proc/cpuinfo (or `text` in the tests).

    Kaggle's 4 CPUs are 2 physical cores, and the processor model differs between runs, so times
    from two runs compare only when both fields match. A field that cannot be read is None.
    """
    if text is None:
        path = Path("/proc/cpuinfo")
        text = path.read_text() if path.exists() else ""
    cpus = []
    for block in text.strip().split("\n\n"):
        pairs = (line.split(":", 1) for line in block.splitlines() if ":" in line)
        cpus.append({k.strip(): v.strip() for k, v in pairs})
    models = sorted({c["model name"] for c in cpus if c.get("model name")})
    cores = {(c.get("physical id"), c.get("core id")) for c in cpus}
    known = all(p is not None and i is not None for p, i in cores)
    return {
        "cpu_model": ", ".join(models) or None,
        "physical_cores": len(cores) if known else None,
    }


@dataclass(frozen=True)
class Book:
    index: int
    kind: str  # "big", "mid" or "small"
    size: int  # rows loaded
    held: int  # rows taken from the stream after the loaded ones, kept out of the table
    start: int  # global index of the book's first loaded chunk

    @property
    def end(self) -> int:
        return self.start + self.size


def layout(
    small_size: int,
    n_small: int,
    held_small: int = 20,
    big_factor: float = BIG_FACTOR,
    mid_factor: float = MID_FACTOR,
) -> list[Book]:
    """The books in dataset order: one big, ten mid, then `n_small` normal ones.

    At `small_size` 1000 and `n_small` 75, 375 and 875 the totals are 200,000, 500,000 and
    1,000,000 chunks. A smaller `small_size` gives the same shape scaled down, for smoke runs.
    Other factors change how large the big and mid books are next to a normal one (#423).
    """
    sizes = [("big", int(big_factor * small_size), HELD_BIG)]
    sizes += [("mid", int(mid_factor * small_size), HELD_MID)] * MID_BOOKS
    sizes += [("small", small_size, held_small)] * n_small
    books, start = [], 0
    for i, (kind, size, held) in enumerate(sizes):
        books.append(Book(i, kind, size, held, start))
        start += size
    return books


def rows_needed(books: list[Book]) -> int:
    """Rows to read from the dataset stream: every loaded row plus every held-back one."""
    return sum(b.size + b.held for b in books)


def percentile(values: list[float], q: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(q * len(ordered)))]


def percentile_interval(values: list[float], q: float, z: float = 1.96) -> tuple[float, float]:
    """95% interval of a percentile: the values at the ranks `z` binomial deviations either side.

    It assumes independent calls. Calls that overlap slow each other down, so the true interval is
    somewhat wider; two copies of the run show how much results move between machines.
    """
    ordered = sorted(values)
    n = len(ordered)
    half = z * math.sqrt(n * q * (1 - q))
    low = max(0, math.floor(n * q - half))
    high = min(n - 1, math.ceil(n * q + half))
    return ordered[low], ordered[high]


def summarize(latencies: list[float], errors: int) -> dict:
    if not latencies:
        return {"calls": 0, "errors": errors}
    return {
        "calls": len(latencies),
        "errors": errors,
        "p50_ms": round(percentile(latencies, 0.5), 1),
        "p95_ms": round(percentile(latencies, 0.95), 1),
        "p95_interval_ms": [round(v, 1) for v in percentile_interval(latencies, 0.95)],
        "p99_ms": round(percentile(latencies, 0.99), 1)
        if len(latencies) >= P99_MIN_CALLS
        else None,
    }


def pages_of(plan: str) -> dict[str, int]:
    """8 kB pages one search touched, from the text of EXPLAIN (ANALYZE, BUFFERS).

    A plan node counts its children's pages, so the first `Buffers:` line of the execution part is
    the whole search. `read` pages came from outside Postgres's own cache.
    """
    execution = re.split(r"^\s*Planning:\s*$", plan, maxsplit=1, flags=re.M)[0]
    line = re.search(r"Buffers: (.*)", execution)
    shared = re.search(r"shared ([^,]*)", line.group(1)) if line else None
    counts = dict(re.findall(r"(hit|read)=(\d+)", shared.group(1))) if shared else {}
    hit, read = int(counts.get("hit", 0)), int(counts.get("read", 0))
    return {"hit": hit, "read": read, "total": hit + read}


def scans_between(before: dict[str, int], after: dict[str, int]) -> dict[str, int]:
    """Scans per index (and `seq_scan`) between two readings; paths not used are left out."""
    used = {name: n - before.get(name, 0) for name, n in after.items()}
    return {name: n for name, n in used.items() if n}


def misses(step: dict) -> list[str]:
    """The targets one copy misses at one size; empty means the size passes in that copy."""
    out = []
    for case in JUDGED_CASES:
        res = step.get("cases", {}).get(case)
        if res is None:
            out.append(f"{case}: not measured")
            continue
        errors = sum(res[leg]["errors"] for leg in ("vec", "kw"))
        if errors:
            out.append(f"{case}: {errors} errors")
        if res["recall_mean"] < MIN_RECALL:
            out.append(f"{case}: recall {res['recall_mean']}")
        if res["total"]["p95_ms"] > MAX_P95_MS:
            out.append(f"{case}: p95 {res['total']['p95_ms']} ms")
    return out


def judge(copies: list[dict], sizes: list[str]) -> dict[str, dict]:
    """Verdict per size over the copies of the full run, by the rule of PREREG-418.md."""
    out = {}
    for size in sizes:
        steps = [c["steps"].get(size, {}) for c in copies]
        found = [misses(s) for s in steps]
        measured = all(all(k in s.get("cases", {}) for k in JUDGED_CASES) for s in steps)
        if not measured:
            verdict = "not measured"
        elif not any(found):
            verdict = "pass"
        else:
            verdict = "fail" if all(found) else "borderline"
        out[size] = {"verdict": verdict, "misses": found}
    return out


def drop_overlong_words(text: str, max_bytes: int = MAX_WORD_BYTES) -> str:
    """The text without unbroken strings of more than `max_bytes` bytes, and without NUL characters.

    The app's `bigram_tsvector` fails on a pair of adjacent words over 2,046 bytes (Postgres's
    limit for one tsvector word), and one such passage stops the load. The row and its vector
    stay, so every size keeps the data it had.
    """
    text = text.replace("\x00", "")
    if len(text.encode()) <= max_bytes:
        return text
    return re.sub(r"\S+", lambda m: "" if len(m[0].encode()) > max_bytes else m[0], text)


def recall_one(
    vectors: np.ndarray,
    ranges: list[tuple[int, int]],
    query: np.ndarray,
    returned: list[int],
    k: int = K,
) -> float:
    """Share of the true top-k (exact dot products over normalised vectors) that were returned.

    `ranges` are the global chunk index ranges the search covered; a returned index outside them
    is a miss. A returned chunk scoring within `TIE_EPS` of the k-th best counts as a hit.
    """
    import numpy as np

    scores = np.concatenate([vectors[s:e] @ query for s, e in ranges])
    kk = min(k, len(scores))
    kth = float(np.partition(scores, len(scores) - kk)[len(scores) - kk])
    offsets = np.cumsum([0] + [e - s for s, e in ranges])
    hits = 0
    for idx in returned:
        for (s, e), off in zip(ranges, offsets, strict=False):
            if s <= idx < e:
                hits += scores[off + idx - s] >= kth - TIE_EPS
                break
    return min(hits, kk) / kk


def kth_scores(
    vectors: np.ndarray,
    ranges: list[tuple[int, int]],
    queries: np.ndarray,
    k: int = K,
    block: int = 50_000,
) -> np.ndarray:
    """The k-th best dot product of each query over the ranges, in blocks (for the big cases)."""
    import numpy as np

    best = np.full((len(queries), k), -np.inf, dtype=np.float32)
    total = 0
    for s, e in ranges:
        total += e - s
        for b in range(s, e, block):
            part = queries @ vectors[b : min(e, b + block)].T
            merged = np.concatenate([best, part], axis=1)
            best = -np.partition(-merged, k - 1, axis=1)[:, :k]
    best.sort(axis=1)
    return best[:, ::-1][:, min(k, total) - 1]


def recall_from_kth(
    vectors: np.ndarray, query: np.ndarray, returned: list[int], kth: float, k: int = K, n: int = K
) -> float:
    """Recall of one query given its k-th best score (from `kth_scores`); `n` = candidates."""

    kk = min(k, n)
    hits = sum(float(vectors[i] @ query) >= kth - TIE_EPS for i in returned)
    return min(hits, kk) / kk
