"""Refusal figures at the shipped cut-off from a new score run (#436). No cut-off is chosen here.

Same pool and dev/test split as #375 (seed 375); only the scores are replaced.

  uv run python experiments/abstain/fixed_cut_436.py [<abstain-scores file>]   (default: #436's)
"""

import json
import sys
from pathlib import Path

import analyse_375 as a
from build_pool import SEED, split_pool

CUT = 0.6929  # ABSTAIN_RERANKED, fixed by #428; not tuned on this run
RESULTS = Path(__file__).parent.parent / "e2e" / "results"
SCORES = Path(sys.argv[1]) if len(sys.argv) > 1 else RESULTS / "abstain-scores-436-rerank.json"

new = {r["id"]: r["top_score"] for r in json.loads(SCORES.read_text("utf-8"))["results"]}
rows = a.load()
part = split_pool(rows, SEED)
for r in rows:
    r["top_score"] = new[r["id"]]
    if r["label"] == "answerable":
        r["original_top_score"] = new[r["id"].removesuffix("-blind") + "-seen"]


def refused(label, which, key="top_score"):
    scores = a.scores(rows, label, part, which, key)
    k, n = sum(s < CUT for s in scores), len(scores)
    low, high = a.wilson(k, n)
    return f"{k} of {n} = {100 * k / n:.1f}% (Wilson 95% {low} to {high})"


print("cut", CUT)
print("test, unanswerable refused:", refused("unanswerable", "test"))
print("test, answerable wrongly refused:", refused("answerable", "test", "original_top_score"))
print("test, reworded answerable wrongly refused:", refused("answerable", "test"))
u = [r["top_score"] for r in rows if r["label"] == "unanswerable"]
print("all of set U refused:", sum(s < CUT for s in u), "of", len(u))
