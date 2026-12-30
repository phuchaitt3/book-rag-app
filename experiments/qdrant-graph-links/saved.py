"""Search by meaning in the saved runs of #561 and #618, side by side (#637). Reads only.

Run from the repository root: python experiments/qdrant-graph-links/saved.py
"""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# folder, sizes, and where the cases are: #618 has one set per keyword store
TESTS = (("qdrant-ships", None), ("qdrant-keyword", "postgres"))


def rows():
    for size in ("200k", "1m"):
        for case in "ABC":
            for folder, arm in TESTS:
                for run in "ab":
                    path = ROOT / folder / "results" / f"results-full-{size}-{run}.json"
                    data = json.loads(path.read_text(encoding="utf-8"))
                    (step,) = data["steps"].values()
                    cases = step[arm] if arm else step
                    row = cases["cases"][case]
                    yield (
                        size,
                        case,
                        data["qdrant"].split()[-1],
                        run,
                        row["vec"]["p50_ms"],
                        row["cpu"]["qdrant_ms"],
                        row["cpu"]["postgres_ms"],
                        row["recall_mean"],
                        cases["rates"][case]["held"],
                    )


if __name__ == "__main__":
    print("size case qdrant run | meaning p50 ms | cpu ms: qdrant, postgres | recall | rate held")
    for size, case, version, run, p50, qdrant, postgres, recall, held in rows():
        print(
            f"{size:>4} {case} {version} {run} | {p50:6.1f} | {qdrant:6.1f} {postgres:6.1f}"
            f" | {recall:.4f} | {held}"
        )
