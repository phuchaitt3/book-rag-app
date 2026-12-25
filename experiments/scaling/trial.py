"""The runner trial of #512 (TRIAL-runner.md): equal runs, repeated, and how far apart they are.

    uv run --no-project --with psutil python trial.py smoke|full|pc-smoke|pc

Calls run.py for each step and writes results/trial.json after every one.
"""

import hashlib
import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent
# The response starts when the search is done, before the model's first word, so its only fake wait
# is the question's embedding. The start time minus it is what the app itself took.
FAKE_MS = 50
DISTURBED_PCT = 15  # other programs' share of the processors; such a run is repeated, and kept
FIT = "30:30,300:90"
RAMP = "60:30,90:30,120:30,150:30,180:30"
STEADY = "80:60"
NEAR = "120:60"  # close to what one copy carries; reported, no limit
PLAN = {
    # Repeats on purpose: a fault that builds up from run to run shows only between equal runs.
    "smoke": [("fit", "30:10,300:20", 3)] + [(f"steady{i}", "80:20", 1) for i in range(1, 5)],
    "pc-smoke": [("ramp1", "15:20,30:20,45:20,60:20", 1)]
    + [(f"steady{i}", "30:20", 1) for i in range(1, 4)],
    # The runner's equal runs at the same share of one copy's capacity, held until as many chats
    # are measured (about 371 and 551), so that the 95th percentile rests on as many requests.
    "pc": [(f"steady{i}", "30:165", 1) for i in range(1, 6)]
    + [(f"near{i}", "48:150", 1) for i in range(1, 4)],
    "full": [("fit", FIT, 3), ("ramp1", RAMP, 1), ("ramp2", RAMP, 1)]
    + [(f"steady{i}", STEADY, 1) for i in range(1, 6)]
    + [(f"near{i}", NEAR, 1) for i in range(1, 4)],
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


def left_behind() -> dict[str, int]:
    """Processes in the containers that sample; the same number before and after every run."""
    return {
        c: len(subprocess.check_output(["docker", "top", c, "-eo", "pid,args"], text=True)
               .split("/tmp/sample-")) - 1
        for c in ("scale512-db-1", "scale512-k3s-1")
    }  # fmt: skip


def main() -> None:
    out: dict = {"runs": []}
    todo = [(*step, 0) for step in PLAN[sys.argv[1]]]
    while todo:
        name, steps, copies, tries = todo.pop(0)
        work = fixed_work_ms()
        subprocess.run(
            [sys.executable, "run.py", name, "--steps", steps, "--copies", str(copies)],
            cwd=HERE,
            check=True,
        )
        if any(left := left_behind().values()):
            raise SystemExit(f"{name} left sampling loops behind: {left}")
        r = json.loads((HERE / "results" / f"{name}.json").read_text(encoding="utf-8"))
        out["hardware"] = r["hardware"]
        out["runs"].append(
            {
                "name": name,
                "disturbed": r["other_programs_cpu_pct"] > DISTURBED_PCT,
                "fixed_work_ms": work,
                "machine_cpu": r["machine_cpu_pct_hold"],
                "steal": r["steal_pct_hold"],
                "other_programs": r["other_programs_cpu_pct"],
                "restarts": sum(c["restarts"] for c in r["copies"]),
                "peak": r["containers_peak"],
                "levels": [
                    lv | {"own_start_p50": round((lv["start_p50"] or 0) - FAKE_MS, 2),
                          "own_start_p95": round((lv["start_p95"] or 0) - FAKE_MS, 2)}
                    for lv in r["levels"]
                ],
            }
        )  # fmt: skip
        if out["runs"][-1]["disturbed"]:
            if tries == 3:
                raise SystemExit(f"{name}: disturbed four times, stopped")
            todo.insert(0, (name, steps, copies, tries + 1))
        keys = ("own_start_p50", "own_start_p95", "read_p95", "per_s")
        for kind in ("steady", "near"):
            equal = [x["levels"][0] for x in out["runs"]
                     if x["name"].startswith(kind) and not x["disturbed"]]  # fmt: skip
            out[f"{kind}_spread_pct"] = {k: spread([x[k] for x in equal]) for k in keys}
        (HERE / "results" / "trial.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    print("TRIAL " + json.dumps(out))


if __name__ == "__main__":
    main()
