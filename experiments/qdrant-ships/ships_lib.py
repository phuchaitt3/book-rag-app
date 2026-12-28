"""Pure helpers of the test of the app's own Qdrant search (#561): the rule of PREREG-561.md.

No database, no network and no numpy here, so the unit tests run in CI.
"""

from __future__ import annotations

import math
import re
from statistics import median

from bench_lib import JUDGED_CASES, MAX_P95_MS, MIN_RECALL
from compare_lib import BASE_QPS, RATES

# The three moments at which both stores are compared id by id (target 4).
COMPARED = ("after_fill", "after_damage", "after_crash")

INTERVAL_S = 300  # how often the app checks today
MAX_CHECK_S = 5.0
INTERVAL_FACTOR = 60  # a check may take at most 1/60 of the time
MAX_CHECK_MIB = 162  # above it a sixth process no longer fits next to five jobs
RATE_STEPS_BELOW = 2

# The line that the check program ends with (vector_check.py; a test compares).
CHECK_LINE = re.compile(
    r"vectors checked in ([\d.]+) s: (\d+) books put right, (\d+) still out of step"
)


def parse_check(log: str) -> dict:
    """What the check program says it did. No such line: it did not finish a pass."""
    found = CHECK_LINE.findall(log)
    if len(found) != 1:
        raise ValueError(f"{len(found)} result lines in the log of the check: {log[-500:]!r}")
    seconds, repaired, out_of_step = found[0]
    return {
        "logged_s": float(seconds),
        "repaired": int(repaired),
        "out_of_step": int(out_of_step),
    }


def targets(run: dict) -> dict[str, bool]:
    """Every target of one run at one size, and whether it is met. A missing figure is an error:
    a run without it is not finished."""
    out = {}
    for case in JUDGED_CASES:
        row = run["cases"][case]
        out[f"{case} recall"] = row["recall_mean"] >= MIN_RECALL
        out[f"{case} p95"] = row["total"]["p95_ms"] <= MAX_P95_MS
        out[f"{case} errors"] = not (row["vec"]["errors"] + row["kw"]["errors"])
    out["same chunks"] = all(run["ids"][moment]["equal"] for moment in COMPARED)
    return out


def judge_size(runs: list[dict]) -> dict[str, bool | None]:
    """Per target: met, missed, or None when two runs disagree and a third has to decide."""
    if len(runs) not in (2, 3):
        raise ValueError(f"{len(runs)} runs; the rule needs two, or three after a disagreement")
    met = [targets(run) for run in runs]
    out: dict[str, bool | None] = {}
    for name in met[0]:
        votes = sum(m[name] for m in met)
        out[name] = None if len(runs) == 2 and votes == 1 else votes >= 2
    return out


def outcome(sizes: dict[str, dict[str, bool | None]]) -> str:
    """A target missed for certain settles it, whatever a third run elsewhere would say."""
    values = [met for size in sizes.values() for met in size.values()]
    if False in values:
        return "fail"
    return "a third run decides" if None in values else "pass"


def interval_s(passes: list[list[float]]) -> int:
    """Seconds between two checks, from the logged times of the passes of each run."""
    slowest = max(median(times) for times in passes)
    if slowest <= MAX_CHECK_S:
        return INTERVAL_S
    # Rounded first: 60 times 5.1 is a hair over 306 in binary.
    return math.ceil(round(slowest * INTERVAL_FACTOR, 6) / INTERVAL_S) * INTERVAL_S


def jobs_per_worker(check_mib: float) -> int:
    """Jobs next to a check, for a worker with 768 MB."""
    return 4 if check_mib > MAX_CHECK_MIB else 5


def steps_below(held: float, others: list[float]) -> int:
    """How many rate steps `held` lies below the lowest of `others`; negative when above."""
    ladder = (0, BASE_QPS, *RATES)
    return ladder.index(min(others)) - ladder.index(held)


def rate_dropped(held: list[float], others: list[float]) -> bool:
    """More than two steps below the lower run of #491, in every run: look for the cause first."""
    return all(steps_below(h, others) > RATE_STEPS_BELOW for h in held)
