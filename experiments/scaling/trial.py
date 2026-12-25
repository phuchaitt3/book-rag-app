"""The runner trial of #512 (TRIAL-runner.md): equal runs, repeated, and how far apart they are.

    uv run --no-project --with psutil python trial.py smoke|full

Calls run.py for each step and writes results/trial.json after every one.
"""

import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent
# The fake model waits this long before its first word (0.05 s embedding + 0.8 s), so the start
# time minus it is what the app itself took. Without this, any two runs look equal.
FAKE_MS = 850
FIT = "15:30,120:90"
RAMP = "20:30,40:30,60:30,80:30"
STEADY = "40:75"
PLAN = {
    "smoke": [("fit", "10:10,120:20", 3), ("ramp1", "20:15,60:15", 1), ("steady1", "40:15", 1)],
    "full": [("fit", FIT, 3), ("ramp1", RAMP, 1), ("ramp2", RAMP, 1)]
    + [(f"steady{i}", STEADY, 1) for i in range(1, 6)],
}


def fixed_work_ms() -> float:
    """Best of five of the same single-threaded work: how fast this processor is right now."""
    data, best = b"x" * 50_000_000, 1e9
    for _ in range(5):
        t = time.perf_counter()
        hashlib.sha256(data).digest()
        best = min(best, (time.perf_counter() - t) * 1000)
    return round(best, 1)


def spread(xs: list[float]) -> float | None:
    """(largest - smallest) / median, in percent."""
    mid = sorted(xs)[len(xs) // 2] if xs else 0
    return round(100 * (max(xs) - min(xs)) / mid, 1) if mid else None


def main() -> None:
    out: dict = {"runs": []}
    for name, steps, copies in PLAN[sys.argv[1]]:
        work = fixed_work_ms()
        subprocess.run(
            [sys.executable, "run.py", name, "--steps", steps, "--copies", str(copies)],
            cwd=HERE,
            check=True,
        )
        r = json.loads((HERE / "results" / f"{name}.json").read_text(encoding="utf-8"))
        out["hardware"] = r["hardware"]
        out["runs"].append(
            {
                "name": name,
                "fixed_work_ms": work,
                "machine_cpu": r["machine_cpu_pct_hold"],
                "steal": r["steal_pct_hold"],
                "other_programs": r["other_programs_cpu_pct"],
                "restarts": sum(c["restarts"] for c in r["copies"]),
                "peak": r["containers_peak"],
                "levels": [
                    lv | {"own_start_p50": (lv["start_p50"] or 0) - FAKE_MS,
                          "own_start_p95": (lv["start_p95"] or 0) - FAKE_MS}
                    for lv in r["levels"]
                ],
            }
        )  # fmt: skip
        equal = [x["levels"][0] for x in out["runs"] if x["name"].startswith("steady")]
        keys = ("own_start_p50", "own_start_p95", "read_p95", "per_s")
        out["steady_spread_pct"] = {k: spread([x[k] for x in equal]) for k in keys}
        (HERE / "results" / "trial.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    print("TRIAL " + json.dumps(out))


if __name__ == "__main__":
    main()
