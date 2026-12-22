"""Print the pass-criteria verdicts of a results file of `bm25_bench.py` as a table.

Run: python report.py results/results-smoke.json
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from bm25_lib import DESIGNS, evaluate, winner

LABELS = {
    "1": "speed at the larger size",
    "2": "growth with the library",
    "3": "p95 at the fixed rate",
    "4": "same results as today",
    "5": "answer quality",
    "6": "disk, times today's",
    "7": "add a book, times today's",
}
STATE = {True: "pass", False: "FAIL", None: "open"}


def table(results: dict[str, Any]) -> str:
    """One row per criterion, one column per design, then the winner by the ADR's rule."""
    sizes = sorted(results["steps"], key=int)
    small, large = sizes[0], sizes[-1]
    verdicts = evaluate(results, small, large)
    if small == large:  # one size only: growth cannot be judged
        verdicts["2"] = {}
    lines = [f"Chunks: {small} and {large}", ""]
    lines.append("| criterion | " + " | ".join(DESIGNS) + " |")
    lines.append("|---" * (len(DESIGNS) + 1) + "|")
    for number, label in LABELS.items():
        cells = []
        for design in DESIGNS:
            v = verdicts[number].get(design)
            if v is None:
                cells.append("-")
                continue
            value = v["value"]
            if isinstance(value, dict):
                value = ", ".join(f"{key} {val}" for key, val in value.items() if val is not None)
            cells.append(STATE[v["pass"]] + ("" if value is None else f" ({value})"))
        lines.append(f"| {number}. {label} | " + " | ".join(cells) + " |")
    lines += ["", f"Winner: {winner(verdicts, results, large)}"]
    return "\n".join(lines)


if __name__ == "__main__":
    print(table(json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))))
