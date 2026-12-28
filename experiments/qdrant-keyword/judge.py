"""Apply the limits and the rule of PREREG-618.md to the runs in results/ and print the tables.

Run: python experiments/qdrant-keyword/judge.py [folder]

It needs results-full-{200k,1m}-{a,b}.json and quality.json, and takes a third copy (c, seed 620)
of a size that has one. A run that did not finish is refused: limit 5 is read by a person from it.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CASES = ("A", "B", "C")
COMPARED = ("after_fill", "after_damage", "after_crash")
STORES = ("postgres", "qdrant")


def limits(step: dict, size: str) -> dict[str, bool]:
    """Every limit of one run, and whether it is met."""
    out = {
        "4 same chunks": all(
            step["ids"][m]["equal"] and not step["ids"][m]["points_without_words"] for m in COMPARED
        ),
        "5 memory": not step["fill"]["code"],
    }
    if size != "1m":
        return out
    for case in CASES:
        row = step["qdrant"]["cases"][case]
        out[f"1 speed {case}"] = row["kw"]["p50_ms"] <= row["vec"]["p50_ms"]
        out[f"2 search {case}"] = (
            row["total"]["p95_ms"] <= 300
            and not row["vec"]["errors"] + row["kw"]["errors"]
            and row["recall_mean"] >= 0.95
        )
        if case != "A":
            out[f"3 rate {case}"] = step["qdrant"]["rates"][case]["held"] >= 20
    return out


def answers_found(quality: dict) -> bool:
    """Limit 6: scope `one`, at most 2 of 208 questions lost net, without and with the reranker."""
    return all(
        len(row["gained"]) - len(row["lost"]) >= -2
        for row in (
            quality[f"one, {word} reranker"]["qdrant - postgres"] for word in ("without", "with")
        )
    )


def decide(runs: dict[str, list[dict[str, bool]]], quality_met: bool) -> str:
    split = False
    for size, met in runs.items():
        for name in met[0]:
            votes = sum(run[name] for run in met)
            if len(met) == 2 and votes == 1:
                split = True
            elif votes < 2:
                return f"fail ({size}: {name})"
    if not quality_met:
        return "fail (6 answers found)"
    return "a third run decides" if split else "pass"


def main(folder: Path) -> None:
    runs: dict[str, list[dict[str, bool]]] = {}
    for size in ("200k", "1m"):
        runs[size] = []
        for copy in "abc":
            path = folder / f"results-full-{size}-{copy}.json"
            if copy == "c" and not path.is_file():
                continue
            run = json.loads(path.read_text(encoding="utf-8"))
            if not run.get("finished"):
                raise SystemExit(f"{path.name} did not finish: {run.get('stopped', 'it failed')}")
            [step] = run["steps"].values()
            runs[size].append(limits(step, size))
            print(f"{size}-{copy}: {run['total_s'] / 60:.0f} min, {run['machine']['cpu_model']}")
            for case in CASES:
                for store in STORES:
                    row, rate = step[store]["cases"][case], step[store]["rates"][case]
                    print(
                        f"  {case} {store}: keyword {row['kw']['p50_ms']} ms, vector"
                        f" {row['vec']['p50_ms']} ms, p95 {row['total']['p95_ms']} ms, recall"
                        f" {row['recall_mean']}, holds {rate['held']}/s, cpu {row['cpu']}"
                    )
            print(" ", {name: "met" if ok else "MISSED" for name, ok in runs[size][-1].items()})
    quality = json.loads((folder / "quality.json").read_text(encoding="utf-8"))
    print("outcome:", decide(runs, answers_found(quality)))


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "results")
