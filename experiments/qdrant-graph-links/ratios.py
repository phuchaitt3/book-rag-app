"""The figures the rule of PREREG-637.md reads, from a saved results file. It names no cause.

Run: python ratios.py results/results-full-200k.json
"""

from __future__ import annotations

import json
import sys

SLOW, NOT_SLOW = 2.0, 1.4  # times arm 1, case C
CONTROL_LIMIT = 1.4  # case B, any two arms
MIN_INDEXED, MIN_RECALL = 0.99, 0.95


def band(ratio: float) -> str:
    return "slow" if ratio >= SLOW else "not slow" if ratio <= NOT_SLOW else "unclear"


def turn_figures(arms: dict, turn: str) -> dict:
    cases = {arm: row["turns"][turn]["cases"] for arm, row in arms.items()}
    ms = {c: {a: cases[a][c]["qdrant_ms_per_search"] for a in arms} for c in ("B", "C")}
    ratios = {c: {a: round(v / ms[c]["1"], 2) for a, v in ms[c].items()} for c in ms}
    return {
        "ms": ms,
        "ratio_to_arm_1": ratios,
        "case_c_band": {a: band(r) for a, r in ratios["C"].items() if a != "1"},
        "arm_4_to_arm_2": round(ms["C"]["4"] / ms["C"]["2"], 2),
        "case_b_spread": round(max(ms["B"].values()) / min(ms["B"].values()), 2),
        "recall_c": {a: cases[a]["C"]["recall_mean"] for a in arms},
        "errors": sum(cases[a][c]["errors"] for a in arms for c in ("B", "C")),
    }


def figures(results: dict) -> dict:
    arms = results["arms"]
    turns = {t: turn_figures(arms, t) for t in ("1", "2")}
    indexed = {a: min(t["indexed_share"] for t in row["turns"].values()) for a, row in arms.items()}
    return {
        "turns": turns,
        "indexed_share": indexed,
        "void_case_b": any(t["case_b_spread"] > CONTROL_LIMIT for t in turns.values()),
        "void_indexed": min(indexed["3"], indexed["4"]) < MIN_INDEXED,
        "arm_4_recall_ok": all(t["recall_c"]["4"] >= MIN_RECALL for t in turns.values()),
    }


if __name__ == "__main__":
    with open(sys.argv[1], encoding="utf-8") as f:
        print(json.dumps(figures(json.load(f)), indent=1))
