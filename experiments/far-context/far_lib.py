"""Pure functions of the far-context experiment (#416): passage sets, scoring, name lookup."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import numpy as np

HITS = 5


def neighbours(i: int, sections: Sequence[str]) -> list[int]:
    """The hit, then the chunk before and the chunk after it, when they are in its section."""
    near = [j for j in (i - 1, i + 1) if 0 <= j < len(sections) and sections[j] == sections[i]]
    return [i, *near]


def expand(hits: Sequence[int], sections: Sequence[str]) -> list[int]:
    """Hits with their neighbours, best hit first, each chunk once."""
    return list(dict.fromkeys(j for i in hits for j in neighbours(i, sections)))


def size(chunks: Sequence[int], lengths: Sequence[int]) -> int:
    return sum(lengths[i] for i in chunks)


def expand_within(
    ranking: Sequence[int], sections: Sequence[str], lengths: Sequence[int], budget: int
) -> list[int]:
    """As many top hits with their neighbours as fit in `budget` characters; at least one hit."""
    best = expand(ranking[:1], sections)
    for n in range(2, len(ranking) + 1):
        more = expand(ranking[:n], sections)
        if size(more, lengths) > budget:
            break
        best = more
    return best


def longest_within(
    ranking: Sequence[int], lengths: Sequence[int], budget: int, at_least: int = HITS
) -> list[int]:
    """The longest prefix of the ranking that fits in `budget` characters."""
    n = min(at_least, len(ranking))
    while n < len(ranking) and size(ranking[: n + 1], lengths) <= budget:
        n += 1
    return list(ranking[:n])


def passed_sets(
    ranking: Sequence[int], sections: Sequence[str], lengths: Sequence[int], hits: int = HITS
) -> dict[str, list[int]]:
    """The chunks each arm passes to the answer model, from today's ranking of one question."""
    base = list(ranking[:hits])
    near = expand(base, sections)
    return {
        "B": base,
        "N": near,
        "N-same": expand_within(ranking, sections, lengths, size(base, lengths)),
        "B-long": longest_within(ranking, lengths, size(near, lengths), hits),
    }


def recall(passed: Sequence[int], groups: Sequence[Sequence[int]]) -> float:
    """Share of the required passages that are passed; any copy of one counts."""
    have = set(passed)
    return sum(bool(have & set(g)) for g in groups) / len(groups)


def paired(new: np.ndarray, base: np.ndarray, seed: int = 416, n: int = 10_000) -> dict[str, Any]:
    """new - base in points, with a paired bootstrap 95% interval over questions."""
    d = np.asarray(new, float) - np.asarray(base, float)
    pick = np.random.default_rng(seed).integers(0, len(d), (n, len(d)))
    low, high = np.percentile(d[pick].mean(1) * 100, [2.5, 97.5])
    return {
        "diff": round(float(d.mean() * 100), 1),
        "ci95": [round(float(low), 1), round(float(high), 1)],
        "better": int((d > 0).sum()),
        "worse": int((d < 0).sum()),
    }


def mean_ci(x: np.ndarray, seed: int = 416, n: int = 10_000) -> dict[str, Any]:
    r = paired(x, np.zeros(len(x)), seed, n)
    return {"value": r["diff"], "ci95": r["ci95"]}


def where_is(name: str, gold: set[int], texts: Sequence[str], sections: Sequence[str]) -> str:
    """The nearest place that has `name`; `texts` and `sections` are normalised by the caller."""
    if any(name in texts[i] for i in gold):
        return "gold chunk"
    if any(name in sections[i] for i in gold):
        return "section path"
    if any(name in texts[j] for i in gold for j in neighbours(i, sections)):
        return "neighbour"
    return "elsewhere" if any(name in t for t in texts) else "not in the book"
