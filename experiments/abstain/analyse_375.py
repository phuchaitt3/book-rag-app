"""Re-evaluate the abstain cut-off on the labelled pool, dev and test apart (#375).

Answerable questions are scored in their original wording for the headline and, as a labelled
sensitivity row, in the reworded wording (see main()).

Offline: arithmetic on the saved scores in `questions.pool.jsonl` (see build_pool.py). No model
or app run. Refusal is the positive class; a question is refused when its top score is
under the cut.

Operating points, both set on the dev part only and each reported once on the test part:
- A: the highest cut with at most 2% of the dev answerable questions under it (the rule of
  `pick_threshold` in experiments/e2e/abstain_threshold.py: ordered[int(0.02 * n)]);
- B: the lowest cut that refuses at least 80% of the dev unanswerable questions.
Also: the 1/2/5% table, the test curve and AUROC, the confusion counts and the metrics, recall by
pattern, the easier check on the original wordings, and 20 more split seeds for the spread.

Intervals: bootstrap 95% (10,000 resamples, seed 375), by passage: answerable questions are
resampled by `source_chunk`, unanswerable ones one by one. The cuts stay fixed in the resamples,
so an interval shows test-sampling noise only; the spread over seeds shows the rest.

  uv run python experiments/abstain/analyse_375.py
"""

from __future__ import annotations

import bisect
import json
import math
import random
from pathlib import Path
from typing import Any

from build_pool import POOL, SEED, split_pool

HERE = Path(__file__).parent
OUT = HERE / "results-375.json"
EXTRA_SEEDS = list(range(1, 21))
REPS = 10_000
Z = 1.959964
SHIPPED_CUT = 0.2557
Rows = list[dict[str, Any]]


def load() -> Rows:
    return [json.loads(line) for line in POOL.read_text("utf-8").splitlines() if line.strip()]


def scores(
    rows: Rows, label: str, part: dict[str, str], which: str, key: str = "top_score"
) -> list[float]:
    return [r[key] for r in rows if r["label"] == label and part[r["id"]] == which]


def cut_a(dev_answerable: list[float], max_false: float = 0.02) -> float:
    ordered = sorted(dev_answerable)
    return ordered[int(max_false * len(ordered))]


def cut_b(dev_unanswerable: list[float], min_recall: float = 0.80) -> float:
    need = math.ceil(min_recall * len(dev_unanswerable))
    for c in [*sorted(set(dev_unanswerable)), math.inf]:
        if sum(s < c for s in dev_unanswerable) >= need:
            return c
    return math.inf  # unreachable: inf refuses all


def wilson(k: int, n: int) -> list[float]:
    if n == 0:
        return [0.0, 0.0]
    p = k / n
    d = 1 + Z * Z / n
    c = (p + Z * Z / (2 * n)) / d
    h = Z * math.sqrt(p * (1 - p) / n + Z * Z / (4 * n * n)) / d
    return [round(100 * max(0.0, c - h), 1), round(100 * min(1.0, c + h), 1)]


def metrics(tp: int, fn: int, fp: int, tn: int) -> dict[str, float]:
    def div(a: float, b: float) -> float:
        return a / b if b else 0.0

    prec, rec = div(tp, tp + fp), div(tp, tp + fn)
    mcc = div(tp * tn - fp * fn, math.sqrt((tp + fp) * (tp + fn) * (tn + fp) * (tn + fn)))
    return {
        "recall": rec,
        "fpr": div(fp, fp + tn),
        "precision": prec,
        "f1": div(2 * prec * rec, prec + rec),
        "accuracy": div(tp + tn, tp + fn + fp + tn),
        "mcc": mcc,
    }


def auroc(un: list[float], ans: list[float]) -> float:
    """P(a refused-class question scores lower than an answerable one); ties count half."""
    ordered = sorted(ans)
    total = 0.0
    for s in un:
        above = len(ordered) - bisect.bisect_right(ordered, s)
        equal = bisect.bisect_right(ordered, s) - bisect.bisect_left(ordered, s)
        total += above + 0.5 * equal
    return total / (len(un) * len(ans))


def confusion(un: list[float], ans: list[float], cut: float) -> tuple[int, int, int, int]:
    tp = sum(s < cut for s in un)
    fp = sum(s < cut for s in ans)
    return tp, len(un) - tp, fp, len(ans) - fp


def point(un: list[float], ans: list[float], cut: float) -> dict[str, Any]:
    tp, fn, fp, tn = confusion(un, ans, cut)
    return {"cut": cut, "tp": tp, "fn": fn, "fp": fp, "tn": tn, **metrics(tp, fn, fp, tn)}


def pct(x: float) -> float:
    return round(100 * x, 1)


def interval(values: list[float]) -> list[float]:
    ordered = sorted(values)
    return [pct(ordered[int(0.025 * len(ordered))]), pct(ordered[int(0.975 * len(ordered))])]


def bootstrap(test: Rows, cuts: dict[str, float]) -> dict[str, dict[str, list[float]]]:
    """95% intervals of every metric at each cut, and of the AUROC, resampling by passage."""
    rng = random.Random(SEED)
    by_chunk: dict[Any, list[float]] = {}
    for r in test:
        if r["label"] == "answerable":
            by_chunk.setdefault(r["source_chunk"], []).append(r["top_score"])
    chunks = list(by_chunk.values())
    un_all = [r["top_score"] for r in test if r["label"] == "unanswerable"]
    draws: dict[str, list[float]] = {}
    for _ in range(REPS):
        ans = [s for c in (chunks[rng.randrange(len(chunks))] for _ in chunks) for s in c]
        un = [un_all[rng.randrange(len(un_all))] for _ in un_all]
        draws.setdefault("auroc", []).append(auroc(un, ans))
        for name, cut in cuts.items():
            for k, v in metrics(*confusion(un, ans, cut)).items():
                draws.setdefault(f"{name}.{k}", []).append(v)
    out: dict[str, dict[str, list[float]]] = {"auroc": {"ci95": interval(draws["auroc"])}}
    for name in cuts:
        out[name] = {k: interval(draws[f"{name}.{k}"]) for k in metrics(1, 1, 1, 1)}
    return out


def one_split(rows: Rows, seed: int) -> dict[str, Any]:
    part = split_pool(rows, seed)
    dev_a, dev_u = (
        scores(rows, "answerable", part, "dev"),
        scores(rows, "unanswerable", part, "dev"),
    )
    test_a, test_u = (
        scores(rows, "answerable", part, "test"),
        scores(rows, "unanswerable", part, "test"),
    )
    cuts = {"A": cut_a(dev_a), "B": cut_b(dev_u)}
    return {
        "seed": seed,
        "cuts": cuts,
        "test": {k: point(test_u, test_a, c) for k, c in cuts.items()},
        "dev": {k: point(dev_u, dev_a, c) for k, c in cuts.items()},
    }


def spread(values: list[float]) -> dict[str, float]:
    s = sorted(values)
    n = len(s)
    return {"min": s[0], "q1": s[n // 4], "median": s[n // 2], "q3": s[(3 * n) // 4], "max": s[-1]}


def headline(rows: Rows) -> dict[str, Any]:
    part = split_pool(rows, SEED)
    test = [r for r in rows if part[r["id"]] == "test"]
    dev_a, dev_u = (
        scores(rows, "answerable", part, "dev"),
        scores(rows, "unanswerable", part, "dev"),
    )
    test_a, test_u = (
        scores(rows, "answerable", part, "test"),
        scores(rows, "unanswerable", part, "test"),
    )
    orig_a = scores(rows, "answerable", part, "test", "original_top_score")  # headline: = test_a
    cuts = {"A": cut_a(dev_a), "B": cut_b(dev_u)}
    intervals = bootstrap(test, cuts)
    ordered = sorted(dev_a)
    table = {}
    for q in (0.01, 0.02, 0.05):
        c = ordered[int(q * len(ordered))]
        table[f"{int(q * 100)}%"] = {
            "dev_cut": c,
            "dev_wrong_refusals": sum(s < c for s in dev_a),
            **{k: v for k, v in point(test_u, test_a, c).items() if k != "cut"},
        }
    test_unique = sorted(set(test_a + test_u))
    curve = [
        {
            "cut": c,
            "recall": sum(s < c for s in test_u) / len(test_u),
            "fpr": sum(s < c for s in test_a) / len(test_a),
        }
        for c in [*test_unique, math.inf]
    ]
    per_pattern: dict[str, Any] = {}
    for name, c in cuts.items():
        per_pattern[name] = {}
        for pat in sorted({r["type"] for r in test if r["label"] == "unanswerable"}):
            sc = [r["top_score"] for r in test if r["type"] == pat]
            k = sum(s < c for s in sc)
            per_pattern[name][pat] = {"n": len(sc), "refused": k, "wilson95": wilson(k, len(sc))}
    result: dict[str, Any] = {
        "seed": SEED,
        "n": {
            "dev": {"answerable": len(dev_a), "unanswerable": len(dev_u)},
            "test": {"answerable": len(test_a), "unanswerable": len(test_u)},
        },
        "unanswerable_share_test": len(test_u) / (len(test_u) + len(test_a)),
        "operating_points": {
            name: {
                "dev": point(dev_u, dev_a, c),
                "test": point(test_u, test_a, c),
                "test_ci95_pct": intervals[name],
                "test_original_wording_fpr": sum(s < c for s in orig_a) / len(orig_a),
            }
            for name, c in cuts.items()
        },
        "table_1_2_5": table,
        "auroc": {
            "dev": auroc(dev_u, dev_a),
            "test": auroc(test_u, test_a),
            "test_ci95_pct": intervals["auroc"]["ci95"],
        },
        "shipped_cut_on_test": point(test_u, test_a, SHIPPED_CUT),
        "recall_by_pattern_test": per_pattern,
        "test_curve": curve,
    }
    return result


def with_answerable_scores(rows: Rows, key: str) -> Rows:
    """Rows whose answerable questions are scored by `key`; unanswerable rows are unchanged."""
    return [{**r, "top_score": r[key]} if r["label"] == "answerable" else r for r in rows]


def run(rows: Rows) -> dict[str, Any]:
    result = headline(rows)
    runs = [one_split(rows, s) for s in EXTRA_SEEDS]
    result["extra_seeds"] = {
        "seeds": EXTRA_SEEDS,
        **{
            name: {
                "cut": spread([r["cuts"][name] for r in runs]),
                "test_recall": spread([r["test"][name]["recall"] for r in runs]),
                "test_fpr": spread([r["test"][name]["fpr"] for r in runs]),
            }
            for name in ("A", "B")
        },
    }
    return result


def show(title: str, result: dict[str, Any]) -> None:
    print(
        f"{title}: seed {SEED}, test share unanswerable {pct(result['unanswerable_share_test'])}%"
    )
    for name, op in result["operating_points"].items():
        t, ci = op["test"], op["test_ci95_pct"]
        print(
            f"  {name}: cut {t['cut']:.4f}  TP {t['tp']} FN {t['fn']} FP {t['fp']} TN {t['tn']}  "
            f"recall {pct(t['recall'])}% {ci['recall']}  FPR {pct(t['fpr'])}% {ci['fpr']}  "
            f"prec {pct(t['precision'])} F1 {pct(t['f1'])} acc {pct(t['accuracy'])} "
            f"MCC {t['mcc']:.2f}"
        )
    print(f"  AUROC test {result['auroc']['test']:.3f} {result['auroc']['test_ci95_pct']}")


def main() -> None:
    rows = load()
    headline_result = run(with_answerable_scores(rows, "original_top_score"))
    part = split_pool(rows, SEED)
    test_u = scores(rows, "unanswerable", part, "test")
    test_reworded = scores(rows, "answerable", part, "test")
    headline_result["cuts_on_reworded_test"] = {
        name: point(test_u, test_reworded, op["test"]["cut"])
        for name, op in headline_result["operating_points"].items()
    }
    out = {
        "note": (
            "headline: answerable questions in their original wording (written with the passage "
            "in view). reworded_sensitivity: the reworded copies (lower word overlap, no check "
            "for meaning drift). Reworded numbers were computed first; the headline was switched "
            "afterwards for the reasons in docs/benchmarks/abstain-history.md."
        ),
        "headline": headline_result,
        "reworded_sensitivity": run(rows),
    }
    OUT.write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    show("headline (original wording)", out["headline"])
    show("sensitivity (reworded)", out["reworded_sensitivity"])
    for name, t in headline_result["cuts_on_reworded_test"].items():
        print(
            f"cut {name} of the headline on the reworded test questions: "
            f"recall {pct(t['recall'])}%  FPR {pct(t['fpr'])}%  (FP {t['fp']} TN {t['tn']})"
        )


if __name__ == "__main__":
    main()
