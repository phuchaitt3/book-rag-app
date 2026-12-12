"""Apply the pre-registered rule of PREREG-291.md to the scores of one run (#291).

Input: `abstain-scores-<label>.json` from experiments/e2e/abstain_scores.py, run on the new
questions plus the 456 book questions, for the reranker-on and reranker-off arms. Nothing here
chooses or moves a threshold: the shipped values are fixed below. A question abstains when its
top passage's score is under the threshold of its arm, or when no passage came back.

  uv run python experiments/abstain/analyse_291.py 291-rerank 291-no-rerank

Sets (by `kind` and id): U = fully unanswerable, new (ids `u3-*`); P = partly answered (`p3-*`);
A-blind and A-seen = the answerable questions of #222; old-blind and old-seen = the 40
unanswerable questions of #222 (reported only to check that this stack matches that run).
Intervals: Wilson 95% (the one the rule uses) and bootstrap 95% (10,000 resamples, seed 222).
Environment: OUT_DIR (experiments/e2e/results).
"""

from __future__ import annotations

import json
import math
import os
import random
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).parent
OUT_DIR = Path(os.environ.get("OUT_DIR", HERE.parent / "e2e" / "results"))
THRESHOLDS = {"rerank": 0.2557, "no-rerank": 0.0299}
GOOD_LOWER_BOUND = 0.85  # PREREG-291.md section 4, reranker arm, set U
Z = 1.959964


def wilson(k: int, n: int) -> tuple[float, float]:
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    denom = 1 + Z * Z / n
    centre = (p + Z * Z / (2 * n)) / denom
    half = Z * math.sqrt(p * (1 - p) / n + Z * Z / (4 * n * n)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


def bootstrap(flags: list[bool], seed: int = 222, reps: int = 10_000) -> tuple[float, float]:
    rng = random.Random(seed)
    n = len(flags)
    means = sorted(sum(flags[rng.randrange(n)] for _ in range(n)) / n for _ in range(reps))
    return (means[int(0.025 * reps)], means[int(0.975 * reps)])


def set_of(row: dict[str, Any]) -> str:
    kind, ident = row["kind"], str(row["id"])
    if kind == "unanswerable":
        if ident.startswith("u3-"):
            return "U"
        return f"old-{row['split']}"
    if kind == "partial":
        return "P"
    return f"A-{kind}"  # A-seen, A-blind


def abstains(row: dict[str, Any], threshold: float) -> bool:
    score = row["top_score"]
    return score is None or score < threshold


def cell(rows: list[dict[str, Any]], threshold: float) -> dict[str, Any]:
    flags = [abstains(r, threshold) for r in rows]
    k, n = sum(flags), len(flags)
    lo, hi = wilson(k, n)
    blo, bhi = bootstrap(flags) if n else (0.0, 0.0)
    return {
        "n": n,
        "abstained": k,
        "pct": round(100 * k / n, 1) if n else None,
        "wilson95": [round(100 * lo, 1), round(100 * hi, 1)],
        "bootstrap95": [round(100 * blo, 1), round(100 * bhi, 1)],
    }


def score_summary(rows: list[dict[str, Any]]) -> dict[str, float | None]:
    got = sorted(r["top_score"] for r in rows if r["top_score"] is not None)
    if not got:
        return {"min": None, "median": None, "max": None}
    return {"min": got[0], "median": got[len(got) // 2], "max": got[-1]}


def analyse(label: str) -> dict[str, Any]:
    payload = json.loads((OUT_DIR / f"abstain-scores-{label}.json").read_text(encoding="utf-8"))
    threshold = THRESHOLDS[label.removeprefix("291-")]
    groups: dict[str, list[dict[str, Any]]] = {}
    for row in payload["results"]:
        groups.setdefault(set_of(row), []).append(row)
    out: dict[str, Any] = {"label": label, "threshold": threshold, "sets": {}}
    for name, rows in sorted(groups.items()):
        out["sets"][name] = {**cell(rows, threshold), "scores": score_summary(rows)}
    categories: dict[str, list[dict[str, Any]]] = {}
    for row in groups.get("U", []):
        categories.setdefault(str(row["category"]), []).append(row)
    out["U_by_category"] = {c: cell(rows, threshold) for c, rows in sorted(categories.items())}
    return out


def fmt(c: dict[str, Any]) -> str:
    return (
        f"{c['abstained']}/{c['n']} = {c['pct']}% "
        f"(Wilson {c['wilson95'][0]}-{c['wilson95'][1]}; bootstrap "
        f"{c['bootstrap95'][0]}-{c['bootstrap95'][1]})"
    )


def main() -> None:
    labels = sys.argv[1:]
    if not labels:
        sys.exit("usage: analyse_291.py <label> [<label> ...]  (e.g. 291-rerank 291-no-rerank)")
    results = [analyse(label) for label in labels]
    for res in results:
        print(f"## {res['label']} (threshold {res['threshold']})")
        for name, cellv in res["sets"].items():
            print(f"- {name}: {fmt(cellv)}; scores {cellv['scores']}")
        print("U by pattern:")
        for cat, cellv in res["U_by_category"].items():
            print(f"- {cat}: {fmt(cellv)}")
        print()
    rerank = next(
        (r for r in results if r["label"].endswith("rerank") and "no-" not in r["label"]), None
    )
    if rerank is not None:
        lower = rerank["sets"]["U"]["wilson95"][0] / 100
        verdict = "good" if lower >= GOOD_LOWER_BOUND else "not good"
        print(f"Rule (reranker on, set U): Wilson lower bound {lower:.3f} vs 0.85 -> {verdict}")
        rerank["verdict"] = verdict
    (OUT_DIR / "abstain-291-summary.json").write_text(
        json.dumps(results, indent=1), encoding="utf-8"
    )


if __name__ == "__main__":
    main()
