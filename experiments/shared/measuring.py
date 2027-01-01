"""Small helpers that measuring scripts share: log lines, the machine, latency percentiles.

Standard library only. Taken from experiments/pgvector-scale/bench_lib.py and bench.py, which
several later experiments borrowed; apps/api/tests/test_experiment_scripts.py compares the two.
"""

from __future__ import annotations

import math
import time
from pathlib import Path

P99_MIN_CALLS = 1000  # under this, p99 rests on a handful of calls and is not reported


def say(*a: object) -> None:
    """Print with the time in front, at once, so that a running notebook shows its progress."""
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def cpu_info(text: str | None = None) -> dict[str, str | int | None]:
    """Processor model and physical core count, from /proc/cpuinfo (or `text` in the tests).

    Kaggle's 4 CPUs are 2 physical cores, and the processor model differs between runs, so times
    from two runs compare only when both fields match. A field that cannot be read is None.
    """
    if text is None:
        path = Path("/proc/cpuinfo")
        text = path.read_text() if path.exists() else ""
    cpus = []
    for block in text.strip().split("\n\n"):
        pairs = (line.split(":", 1) for line in block.splitlines() if ":" in line)
        cpus.append({k.strip(): v.strip() for k, v in pairs})
    models = sorted({c["model name"] for c in cpus if c.get("model name")})
    cores = {(c.get("physical id"), c.get("core id")) for c in cpus}
    known = all(p is not None and i is not None for p, i in cores)
    return {
        "cpu_model": ", ".join(models) or None,
        "physical_cores": len(cores) if known else None,
    }


def percentile(values: list[float], q: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(q * len(ordered)))]


def percentile_interval(values: list[float], q: float, z: float = 1.96) -> tuple[float, float]:
    """95% interval of a percentile: the values at the ranks `z` binomial deviations either side.

    It assumes independent calls. Calls that overlap slow each other down, so the true interval is
    somewhat wider; two copies of the run show how much results move between machines.
    """
    ordered = sorted(values)
    n = len(ordered)
    half = z * math.sqrt(n * q * (1 - q))
    low = max(0, math.floor(n * q - half))
    high = min(n - 1, math.ceil(n * q + half))
    return ordered[low], ordered[high]


def summarize(latencies: list[float], errors: int) -> dict:
    if not latencies:
        return {"calls": 0, "errors": errors}
    return {
        "calls": len(latencies),
        "errors": errors,
        "p50_ms": round(percentile(latencies, 0.5), 1),
        "p95_ms": round(percentile(latencies, 0.95), 1),
        "p95_interval_ms": [round(v, 1) for v in percentile_interval(latencies, 0.95)],
        "p99_ms": round(percentile(latencies, 0.99), 1)
        if len(latencies) >= P99_MIN_CALLS
        else None,
    }
