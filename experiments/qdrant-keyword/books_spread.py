"""Do the chosen books decide whether a keyword search in Qdrant is slow? (#645)

Reads the saved #618 runs only. The books of every search are drawn again from the run's seed, as
`bench.make_specs` drew them, then a logistic fit on the first 1,000 searches of case B guesses
slow or fast for the last 500, which it has not seen.

Run: uv run --frozen --with numpy python experiments/qdrant-keyword/books_spread.py
"""

import json
import random
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "pgvector-scale"))

from bench_lib import MID_BOOKS  # noqa: E402

TUNING_PER_BOOK = 5  # as in qdrant-compare/compare.py: texts the timed searches never use
SLOW_MS = 40  # between the two groups of times, about 22 and 65 ms; few searches lie near it
STEP = "200000"


def same_text(times: np.ndarray, texts: list[tuple[int, int]]) -> float:
    """Rank correlation between searches with the same text. Near 0 in Postgres would mean that
    the redrawn searches do not line up with the saved times."""
    ranks = np.argsort(np.argsort(times)).astype(float)
    groups = defaultdict(list)
    for i, text in enumerate(texts):
        groups[text].append(i)
    pairs = [(i, j) for g in groups.values() for n, i in enumerate(g) for j in g[n + 1 :]]
    i, j = np.array(pairs).T
    return float(np.corrcoef(np.r_[ranks[i], ranks[j]], np.r_[ranks[j], ranks[i]])[0, 1])


def report(tag: str) -> None:
    run = json.loads((HERE / "results" / f"results-{tag}.json").read_text())
    args, n_books = run["args"], run["steps"][STEP]["books"]
    lines = (HERE / "results" / f"latencies-{tag}.jsonl").read_text().splitlines()
    times = {r["label"]: np.array(r["kw_ms"], float) for r in map(json.loads, lines)}
    kw = times[f"{STEP}-app-qdrant-B"]

    small = list(range(MID_BOOKS + 1, n_books))
    rng = random.Random(f"{args['seed']}-B-{STEP}")
    picked, texts = np.zeros((len(kw), len(small))), []
    for i in range(len(kw)):
        books = rng.sample(small, 10)
        source = rng.choice(books)
        texts.append((source, rng.choice(range(args["held_small"] - TUNING_PER_BOOK))))
        picked[i, [b - small[0] for b in books]] = 1

    slow = (kw > SLOW_MS).astype(float)
    weights, bias = np.zeros(len(small)), 0.0
    for _ in range(800):
        error = 1 / (1 + np.exp(-(picked[:1000] @ weights + bias))) - slow[:1000]
        weights -= 0.002 * (picked[:1000].T @ error + weights)
        bias -= 0.002 * error.sum()
    right = np.mean((picked[1000:] @ weights + bias > 0) == (slow[1000:] == 1))
    apart = weights < (weights.max() + weights.min()) / 2
    none_apart = picked[:, apart].sum(axis=1) == 0

    print(tag)
    print(f"  same text, Postgres: {same_text(times[f'{STEP}-app-postgres-B'], texts):.2f}")
    print(f"  unseen searches guessed right: {right:.1%}, always the same guess: "
          f"{max(slow[1000:].mean(), 1 - slow[1000:].mean()):.1%}")  # fmt: skip
    print(f"  books that make a search fast: {apart.sum()} of {len(small)}")
    for name, group in (("none of them picked", none_apart), ("at least one", ~none_apart)):
        print(f"  {name}: {group.sum()} searches, {slow[group].mean():.1%} slow, "
              f"median {np.median(kw[group]):.0f} ms")  # fmt: skip


for name in ("full-200k-a", "full-200k-b"):
    report(name)
