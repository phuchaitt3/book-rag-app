"""Apply the rule of PREREG-561.md to the full runs and print the tables of the result page.

Run: python experiments/qdrant-ships/judge.py [folder with the results-full-*.json files]

It needs copies a and b of every size, and takes a third copy (c, seed 420) of a size that has one.
A run that is not complete, or that did not run as the plan says, is refused and not judged.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path += [str(HERE), str(HERE.parent / "pgvector-scale"), str(HERE.parent / "qdrant-compare")]

from bench_lib import JUDGED_CASES  # noqa: E402
from compare_lib import BASE_QPS  # noqa: E402
from ships_lib import (  # noqa: E402
    interval_s,
    jobs_per_worker,
    judge_size,
    outcome,
    rate_dropped,
)

SIZES = {"200000": ("200k", 75), "500000": ("500k", 375), "1000000": ("1m", 875)}
SEEDS = {"a": "418", "b": "419", "c": "420"}
OLD = HERE.parent / "qdrant-compare" / "results"


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def problems(run: dict, size: str, copy: str) -> list[str]:
    """Why a run does not count; empty when it does."""
    if not run.get("finished"):
        return [f"not finished: {run.get('stopped', 'it failed')}"]
    out = []
    planned = {
        "small_size": 1000,
        "steps": SIZES[size][1],
        "seed": SEEDS[copy],
        "seconds": 300,
        "qps": BASE_QPS,
        "rate_seconds": 30,
        "n_queries": 200,
    }
    for name, value in planned.items():
        if run["args"][name] != value:
            out.append(f"{name} is {run['args'][name]}, planned {value}")
    if list(run["steps"]) != [size]:
        return [*out, f"it holds the sizes {list(run['steps'])}"]
    if not run["steps"][size]["ids"]["crashed"]["missing_in_qdrant"]:
        out.append("the crash left nothing to repair")
    checks = run["steps"][size]["checks"]
    if len(checks["quiet"]) != 5:
        out.append(f"{len(checks['quiet'])} quiet checks, planned 5")
    if set(checks["under_load"]) != set(JUDGED_CASES):
        out.append(f"checks under load only in {sorted(checks['under_load'])}")
    rows = {f"quiet check {i + 1}": row for i, row in enumerate(checks["quiet"])}
    rows |= {f"check under load {case}": row for case, row in checks["under_load"].items()}
    for name, row in rows.items():
        if row["code"] or row["repaired"] or row["out_of_step"]:
            out.append(
                f"{name}: code {row['code']}, {row['repaired']} put right,"
                f" {row['out_of_step']} out of step"
            )
        if "after_s" in row and not 0 < row["after_s"] < run["args"]["seconds"]:
            out.append(f"{name} started after {row['after_s']} s, outside the measurement")
    return out


def all_checks(step: dict) -> list[dict]:
    """Every pass of the check program in a run, the first fill included."""
    checks = step["checks"]
    return [
        step["fill"],
        *checks["quiet"],
        *checks["under_load"].values(),
        checks["repair"],
        step["crash"]["check"],
    ]


def settled(runs: dict[str, dict[str, dict]]) -> dict:
    """How often the check runs and how many jobs fit next to it. The rule reads both figures from
    copies a and b, whether or not there is a third."""
    passes = [
        [row["logged_s"] for row in runs["1000000"][copy]["checks"]["quiet"]] for copy in "ab"
    ]
    highest = max(
        row["own_mib"]
        for copies in runs.values()
        for run in copies.values()
        for row in all_checks(run)
    )
    return {
        "quiet_passes_s": passes,
        "interval_s": interval_s(passes),
        "highest_own_mib": highest,
        "jobs_per_worker": jobs_per_worker(highest),
    }


def dropped(runs: dict[str, dict], old: list[dict]) -> dict[str, bool]:
    """Per case: is the rate more than two steps below #491 in every run?"""
    return {
        case: rate_dropped(
            [run["rates"][case]["held"] for run in runs.values()],
            [run["rates"][case]["held"] for run in old],
        )
        for case in JUDGED_CASES
    }


def read_runs(folder: Path) -> tuple[dict[str, dict[str, dict]], dict[str, bool]]:
    """Size -> copy -> what the run measured; and per size, whether every run had the processor of
    #491. Stops when a run does not count."""
    model = load(OLD / "results-full-a.json")["machine"]["cpu_model"]
    runs: dict[str, dict[str, dict]] = {}
    same: dict[str, bool] = {}
    refused = False
    for size, (short, _) in SIZES.items():
        runs[size], same[size] = {}, True
        for copy in SEEDS:
            path = folder / f"results-full-{short}-{copy}.json"
            if copy == "c" and not path.is_file():
                continue
            run = load(path)
            wrong = problems(run, size, copy)
            cpu = run["machine"]["cpu_model"]
            same[size] &= cpu == model
            print(f"{short}-{copy}: {run['total_s'] / 60:.0f} min, {cpu}, {wrong or 'complete'}")
            refused |= bool(wrong)
            if not wrong:
                runs[size][copy] = run["steps"][size]
    if refused:
        raise SystemExit("the rule needs every run complete and as planned")
    return runs, same


def table(head: list[str], rows: list[list[object]]) -> None:
    print("\n| " + " | ".join(head) + " |\n" + "|---" * len(head) + "|")
    for row in rows:
        print("| " + " | ".join(str(cell) for cell in row) + " |")


def main(folder: Path) -> None:
    runs, same = read_runs(folder)
    old_runs = [load(OLD / f"results-full-{copy}.json") for copy in "ab"]
    old = {size: [run["steps"][size]["qdrant"] for run in old_runs] for size in SIZES}

    def each(size: str, pick) -> str:
        return ", ".join(str(pick(run)) for run in runs[size].values())

    def rate(run: dict, case: str) -> str:
        row = run["rates"][case]
        return ("at least " if row["at_least"] else "") + str(row["held"])

    rows = []
    for size in runs:
        for case in JUDGED_CASES:
            rows.append(
                [
                    size,
                    case,
                    each(size, lambda r, c=case: r["cases"][c]["recall_mean"]),
                    each(size, lambda r, c=case: r["cases"][c]["total"]["p95_ms"]),
                    each(
                        size,
                        lambda r, c=case: (
                            r["cases"][c]["vec"]["errors"] + r["cases"][c]["kw"]["errors"]
                        ),
                    ),
                    each(size, lambda r, c=case: rate(r, c)),
                    ", ".join(rate(r, case) for r in old[size]) if same[size] else "-",
                ]
            )
    table(["Size", "Case", "Recall", "p95 ms", "Errors", "Rate", "Rate in #491"], rows)

    rows = [
        [size, moment, *(each(size, lambda r, m=moment, k=key: r["ids"][m][k]) for key in keys)]
        for keys in [("missing_in_qdrant", "only_in_qdrant", "equal")]
        for size in runs
        for moment in ("after_fill", "damaged", "after_damage", "crashed", "after_crash")
    ]
    table(["Size", "Moment", "Missing in Qdrant", "Only in Qdrant", "Same"], rows)

    rows = []
    for size in runs:
        for name, pick in {
            "first fill": lambda r: [r["fill"]],
            "nothing to repair": lambda r: r["checks"]["quiet"],
            "while searches run": lambda r: r["checks"]["under_load"].values(),
            "repair of the damage": lambda r: [r["checks"]["repair"]],
            "after the crash": lambda r: [r["crash"]["check"]],
        }.items():
            for copy, run in runs[size].items():
                found = list(pick(run))
                cells = (
                    ", ".join(str(row[key]) for row in found)
                    for key in ("logged_s", "wall_s", "repaired", "own_mib")
                )
                rows.append([size, copy, name, *cells])
    head = ["Size", "Run", "Check", "Logged s", "With start s", "Put right", "Own MiB"]
    table(head, rows)

    met = {size: judge_size(list(copies.values())) for size, copies in runs.items()}
    result = {
        "targets": met,
        "outcome": outcome(met),
        "check": settled(runs),
        "rate_dropped": {
            size: dropped(runs[size], old[size]) if same[size] else "other processor"
            for size in runs
        },
        "job_copy": {s: [r["job_copy"] for r in c.values()] for s, c in runs.items()},
        "add_book": {s: [r["add_book"] for r in c.values()] for s, c in runs.items()},
        "halves": {s: [r["checks"]["halves"] for r in c.values()] for s, c in runs.items()},
    }
    print("\n" + json.dumps(result, indent=1))


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / "results")
