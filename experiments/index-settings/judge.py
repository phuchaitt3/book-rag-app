"""Apply the rule of PREREG-521.md to the six full runs and print the tables of the result page.

Run: python experiments/index-settings/judge.py [folder with the results-full-*.json files]
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path += [str(HERE), str(HERE.parent / "pgvector-scale")]

from bench_lib import JUDGED_CASES, misses  # noqa: E402
from screen_lib import CANDIDATES, judge  # noqa: E402

SIZES = {"200000": "200k", "500000": "500k", "1000000": "1m"}
COPIES = ("a", "b")


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def main(folder: Path) -> None:
    old = [load(HERE.parent / f"qdrant-compare/results/results-full-{c}.json") for c in COPIES]
    copies: dict[str, list[dict]] = {}
    for size, short in SIZES.items():
        copies[size] = []
        for i, copy in enumerate(COPIES):
            run = load(folder / f"results-full-{short}-{copy}.json")
            same = run["machine"]["cpu_model"] == old[i]["machine"]["cpu_model"]
            state = "finished" if run.get("finished") else f"NOT FINISHED: {run.get('stopped')}"
            print(
                f"{short}-{copy}: {state}, {run['total_s'] / 60:.0f} min, processor of #491: {same}"
            )
            if not (run.get("finished") and same):
                raise SystemExit("the rule needs every run complete, on the processor of #491")
            copies[size].append(run["steps"][size])
    qdrant = {size: [r["steps"][size]["qdrant"] for r in old] for size in SIZES}

    print("\n| Size | Case | Candidate | Recall | p95 ms | Processor ms | Rate | Rate, Qdrant |")
    print("|---|---|---|---|---|---|---|---|")
    for size, runs in copies.items():
        for case in JUDGED_CASES:
            for name in CANDIDATES:
                rows = [run[name]["cases"][case] for run in runs]
                rate, other = (
                    ", ".join(
                        ("at least " if x["at_least"] else "") + str(x["held"])
                        for x in (arm["rates"][case] for arm in arms)
                    )
                    for arms in ([run[name] for run in runs], qdrant[size])
                )
                cells = (
                    ", ".join(str(row["recall_mean"]) for row in rows),
                    ", ".join(f"{row['total']['p95_ms']:.0f}" for row in rows),
                    ", ".join(f"{row['cpu']['postgres_ms']:.0f}" for row in rows),
                )
                print(f"| {size} | {case} | {name} | {' | '.join(cells)} | {rate} | {other} |")
    print("\n" + json.dumps(judge(copies, qdrant, misses), indent=1))


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "results")
