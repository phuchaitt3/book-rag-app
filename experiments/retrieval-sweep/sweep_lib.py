"""Pure functions of the retrieval sweep (#417). Rules: PREREG-417.md."""

from __future__ import annotations

import math
import random
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, NamedTuple

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "far-context"))
import far_lib as f

from book_rag.chunking.chunker import _sentences
from book_rag.parsing import ParsedBook
from book_rag.retrieval.fusion import reciprocal_rank_fusion

SEED = 417
CANDIDATES = (10, 20, 30, 50)
RRF_K = (10, 30, 60, 100)
DEPTHS = (5, 10, 20, 30, 40, 60)
TOP_K = (3, 5, 6, 8, 11, 15, 20)


class Config(NamedTuple):
    candidates: int = 30
    k: int = 60
    depth: int = 0  # 0: reranker off


class Size(NamedTuple):
    max_chars: int = 1200
    overlap: int = 150
    always: bool = False  # always repeat the last sentence when it fits

    @property
    def name(self) -> str:
        return f"{self.max_chars}/{self.overlap}" + " always" * self.always

    @property
    def depth(self) -> int:
        """Reranks about as much text as 20 chunks of 1,200 characters."""
        return round(20 * 1200 / self.max_chars)


SIZES = [
    Size(600, 75), Size(900, 110), Size(1200, 0), Size(), Size(1800, 225), Size(2400, 300),
    Size(1200, 150, True),
]  # fmt: skip
TODAY = {"off": Config(), "on": Config(depth=20)}


def halves(sources: Sequence[Any], seed: int = SEED) -> np.ndarray:
    """True for half A. Questions of one source passage stay together."""
    groups = sorted(set(sources))
    random.Random(seed).shuffle(groups)
    in_a: set[Any] = set()
    for g in groups:
        if sum(s in in_a for s in sources) >= len(sources) // 2:
            break
        in_a.add(g)
    return np.array([s in in_a for s in sources])


def fuse(vector: Sequence[int], text: Sequence[int], c: Config) -> list[int]:
    """The app's fused order for one question, from both searches saved deep enough."""
    lists = [list(vector[: c.candidates]), list(text[: c.candidates])]
    return [i for i, _ in reciprocal_rank_fusion(lists, k=c.k)]


def rerank(fused: Sequence[int], depth: int, score: Callable[[int], float]) -> list[int]:
    """The app's order with a reranker: the head by score, then the rest in fused order."""
    return sorted(fused[:depth], key=score, reverse=True) + list(fused[depth:])


def changed(c: tuple[Any, ...], today: tuple[Any, ...]) -> int:
    return sum(a != b for a, b in zip(c, today, strict=True))


def config_ties(today: Config) -> Callable[[Config], tuple[float, ...]]:
    """The plan's order among equal hit rates: smaller is preferred."""
    return lambda c: (changed(c, today), c.depth, c.candidates, abs(math.log(c.k / today.k)))


def size_ties(today: Size) -> Callable[[Size], tuple[float, ...]]:
    return lambda z: (changed(z, today), abs(math.log(z.max_chars / today.max_chars)), z.overlap)


def best[T](
    hits: Mapping[T, np.ndarray], rows: np.ndarray, ties: Callable[[T], tuple[float, ...]]
) -> list[T]:
    """Options from the highest hit rate down; ties by the order fixed in the plan."""
    return sorted(hits, key=lambda x: (-int(hits[x][rows].sum()), *ties(x)))


def two_way[T: (Config, Size)](
    hits: Mapping[T, np.ndarray],
    half_a: np.ndarray,
    today: T,
    ties: Callable[[T], tuple[float, ...]],
) -> dict[str, Any]:
    """Choose on each half, report on the other, and judge the pooled held-out gain."""
    everything = np.ones(len(half_a), dtype=bool)
    from_a, from_b, final = (best(hits, x, ties)[0] for x in (half_a, ~half_a, everything))
    held_out = np.where(half_a, hits[from_b], hits[from_a])
    base = hits[today]
    gain = f.paired(held_out, base, SEED)
    loses = [bool(hits[final][h].mean() < base[h].mean()) for h in (half_a, ~half_a)]
    return {
        "chosen on A": from_a._asdict(),
        "chosen on B": from_b._asdict(),
        "chosen on all": final._asdict(),
        "A's choice on B": f.paired(hits[from_a][~half_a], base[~half_a], SEED),
        "B's choice on A": f.paired(hits[from_b][half_a], base[half_a], SEED),
        "held-out gain": gain,
        "loses in a half": any(loses),
        "adopt": gain["ci95"][0] > 0 and not any(loses) and final != today,
    }


def cheaper_options(today: Config) -> list[Config]:
    options = [today._replace(candidates=c) for c in (10, 20)]
    if today.depth:
        options += [today._replace(depth=d) for d in (5, 10)]
    return options


def best_case(
    hits: Mapping[Any, np.ndarray], today: np.ndarray, half_a: np.ndarray
) -> dict[str, Any]:
    """The stop rule. `hits` holds nan where a missing score could change the result, but never for
    a question that today's setting misses: no win is overlooked and no loss is assumed. Every
    option may be the one reported on A, and every option the one reported on B: if even the best
    pair has an interval that does not start above 0, no full scoring could adopt anything."""
    won, lost = ({o: test(h) for o, h in hits.items()} for test in (today.__lt__, today.__gt__))
    pairs = {}
    for on_a in hits:
        for on_b in hits:
            n = [int(x[on_a][half_a].sum() + x[on_b][~half_a].sum()) for x in (won, lost)]
            pairs[n[0], n[1]] = None
    intervals = {}
    for w, x in pairs:
        change = np.zeros(len(today))
        change[:w], change[w : w + x] = 1, -1
        intervals[w, x] = f.paired(change, np.zeros(len(today)), SEED)["ci95"]
    top = max(intervals, key=lambda k: (intervals[k][0], k[0] - k[1]))
    return {
        "won at most": top[0],
        "lost at least": top[1],
        "ci95": intervals[top],
        "stop": not intervals[top][0] > 0,
    }


def cheaper(hits: Mapping[Config, np.ndarray], today: Config) -> dict[str, int]:
    """Questions that lose their passage when one setting gets cheaper and the rest stays."""
    return {
        f"candidates {c.candidates}, depth {c.depth}": int((hits[today] > hits[c]).sum())
        for c in cheaper_options(today)
    }


def smallest_near_20(rates: Mapping[int, float], margin: float = 0.01) -> int:
    """The smallest top_k within `margin` of the hit rate at 20."""
    return min(k for k, r in rates.items() if r >= rates[20] - margin - 1e-9)


def reciprocal_rank(ranking: Sequence[int], gold: Sequence[int], depth: int = 10) -> float:
    return next((1 / n for n, i in enumerate(ranking[:depth], 1) if i in gold), 0.0)


def nearest_length(ranking: Sequence[int], lengths: Sequence[int], budget: int) -> list[int]:
    """The prefix whose length in characters is nearest to `budget`; at least one chunk."""
    totals = np.cumsum([lengths[i] for i in ranking])
    return list(ranking[: int(np.argmin(np.abs(totals - budget))) + 1])


def chunk_texts(book: ParsedBook, size: Size) -> list[dict[str, str]]:
    """The app's chunker; `always` also repeats a last sentence longer than `overlap` when the
    next new sentence still fits. With `always` off it must equal `chunk_book` (tested)."""
    max_chars, overlap, always = size
    out = []
    for section in book.sections:
        text = " ".join(s.text for s in section.segments)
        spans = _sentences(text, max_chars)
        first = 0
        while first < len(spans):
            last = first
            while last + 1 < len(spans) and spans[last + 1][1] - spans[first][0] <= max_chars:
                last += 1
            out.append(
                {"text": text[spans[first][0] : spans[last][1]], "section_path": section.path}
            )
            if last + 1 >= len(spans):
                break
            nxt = last + 1
            while nxt - 1 > first and spans[last][1] - spans[nxt - 1][0] <= overlap:
                nxt -= 1
            if always and nxt == last + 1:
                nxt = last
            while nxt <= last and spans[last + 1][1] - spans[nxt][0] > max_chars:
                nxt += 1
            first = nxt
    return out
