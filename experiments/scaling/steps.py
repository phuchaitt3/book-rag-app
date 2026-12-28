"""Steps C to F of the scaling test (#512): which signal should add a copy? Plan: PREREG-512.md.

    PYTHONPATH=../load uv run --frozen --with psutil python steps.py MODE PART JOB   (after up.sh)

MODE is smoke or full. PART is sizes (the slow half of step B), fast (C), slow (D and E) or
workers (F). JOB (1 to 3) turns the order of the setups, so that each comes first once.
Everything that is compared runs in one job. Writes results/steps.json after every run.
"""

import json
import sys
import time
import traceback
from collections.abc import Callable
from pathlib import Path

import checks  # reads MODE and PART from sys.argv
import run
import trial

HERE = Path(__file__).parent
SMOKE, PART, JOB = sys.argv[1] == "smoke", sys.argv[2], int(sys.argv[3])
CPU, ANSWERS = "60", "15"  # targets: percent of a copy's limit; answers in progress per copy
FAST_STEPS = "30:10,240:30" if SMOKE else "30:30,240:165"
# 15, not 20: slow answers start together, and 20 at once already passed the answers target.
SLOW_STEPS = "15:20,90:40" if SMOKE else "15:45,90:165"


def shape(first_word: float, word: float) -> None:
    """How long the fake model waits before its first word and between words."""
    run.set_copies("api", 1)
    run.kube("set", "env", "deploy/api", f"FAKE_FIRST_TOKEN_DELAY={first_word}",
             f"FAKE_TOKEN_DELAY={word}")  # fmt: skip
    run.kube("rollout", "status", "deploy/api", "--timeout=180s")


def copy_cpu(r: dict) -> list[float | None]:
    """Median processor use of the API copies together per level, in thousandths of a processor.

    `kubectl top` is about 15 to 20 s old, so the first 20 s of every hold are left out.
    """
    holds = [tuple(map(int, s.split(":"))) for s in r["steps"].split(",")]
    begin, out = -sum(run.RISE + h for _, h in holds[:-1]), []
    for _, hold in holds:
        at: dict[int, float] = {}
        for t, cpu, _mem in r["top"]:
            if begin + run.RISE + 20 <= t <= begin + run.RISE + hold:
                at[t] = at.get(t, 0) + float(cpu.rstrip("m"))
        out.append(run.pct(list(at.values()), 0.5))
        begin += run.RISE + hold
    return out


def one(name: str, steps: str, *options: str) -> dict:
    work = trial.fixed_work_ms()
    r = checks.load(name, steps, *options)
    if any(left := trial.left_behind().values()):
        raise SystemExit(f"{name} left sampling loops behind: {left}")
    keys = ("rule", "target", "copies_at_start", "recovery_s", "copy_minutes_after_jump",
            "requests_all", "failed_requests", "failed_at_s", "failed_status", "rescales", "copies",
            "action", "db_connections_max", "machine_cpu_pct_hold", "steal_pct_hold",
            "other_programs_cpu_pct", "containers_peak", "levels", "windows")  # fmt: skip
    return {"hardware": r["hardware"], "fixed_work_ms": work, "copy_cpu_m": copy_cpu(r)} | {
        k: r[k] for k in keys
    }


def rule(steps: str, kind: str) -> dict:
    if kind == "fixed3":
        return one("fixed3", steps, "--copies", "3")
    return one(kind, steps, "--rule", kind, "--target", CPU if kind == "cpu" else ANSWERS)


def turned(kinds: list[str]) -> list[str]:
    n = (JOB - 1) % len(kinds)
    return kinds[n:] + kinds[:n]


def slow_stop() -> dict:
    """Step E: 1 of 2 copies is told to stop while about 34 slow answers run on each."""
    return one("slow-stop", "100:70" if SMOKE else "100:100", "--copies", "2", "--do", "stop",
               "--at", "50")  # fmt: skip


def plan() -> list[tuple[str, Callable[[], dict]]]:
    if PART == "sizes":
        hold = 25 if SMOKE else 45
        slow = ",".join(f"{n}:{hold}" for n in (90, 130, 170, 210, 250))
        return [
            ("ramp-fast", lambda: one("ramp-fast", "90:30,120:30,150:30")),
            ("ramp-slow", lambda: (shape(3, 0.3), one("ramp-slow", slow))[1]),
        ]
    if PART == "fast":
        return [(k, lambda k=k: rule(FAST_STEPS, k)) for k in turned(["fixed3", "cpu", "answers"])]
    if PART == "slow":
        shape(3, 0.3)
        return [
            *((k, lambda k=k: rule(SLOW_STEPS, k)) for k in turned(["cpu", "answers"])),
            ("slow-stop", slow_stop),
        ]
    return [
        (k, lambda k=k, n=n: checks.workers(k, CPU if k == "cpu" else "", 500 * n))
        for n, k in enumerate(turned(["queue", "cpu"]))
    ]


def main() -> None:
    (HERE / "results").mkdir(exist_ok=True)
    out: dict = {"mode": "smoke" if SMOKE else "full", "part": PART, "job": JOB, "runs": {}}
    failed = False
    for name, step in plan():
        begin = time.time()
        try:
            got = step()
        except (Exception, SystemExit) as e:
            traceback.print_exc()
            got, failed = {"error": str(e)[-1500:]}, True
        out["runs"][name] = got | {"took_s": round(time.time() - begin)}
        (HERE / "results" / "steps.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
        print(f"STEP {name}: {json.dumps(out['runs'][name])}", flush=True)
    if failed:
        raise SystemExit("a run did not finish; see results/steps.json")


if __name__ == "__main__":
    main()
