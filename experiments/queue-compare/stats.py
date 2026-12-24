"""Pure helpers: what the job logs say (#419). No queue and no database, so CI can test them."""

from __future__ import annotations

from collections import defaultdict
from statistics import median

MAX_WAIT_P95_S = 1.0
MAX_LAG_S = 5.0
P99_MIN = 1000
MAX_LATE_P95_S = 0.05
DRIVER_BUSY = 1.5  # of the driver's 2 processors


def percentile(values: list[float], q: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(q * len(ordered)))]


def summary(values: list[float], digits: int = 4) -> dict:
    if not values:
        return {"n": 0}
    out = {"n": len(values), "p50": percentile(values, 0.5), "p95": percentile(values, 0.95)}
    out["p99"] = percentile(values, 0.99) if len(values) >= P99_MIN else None
    return {k: round(v, digits) if isinstance(v, float) else v for k, v in out.items()}


def step_result(rows: list[dict], planned: int, sent: int, last_planned: float) -> dict:
    """One rate: waits from planned send to first start, and whether the queue kept up."""
    first: dict[int, dict] = {}
    for r in rows:
        if r["e"] == "start" and (r["job"] not in first or r["t"] < first[r["job"]]["t"]):
            first[r["job"]] = r
    waits = [r["t"] - r["planned"] for r in first.values()]
    lag = max((r["t"] for r in first.values()), default=float("inf")) - last_planned
    out = {"planned": planned, "sent": sent, "started": len(first), "wait_s": summary(waits)}
    out["lag_s"] = round(lag, 3)
    out["keeps_up"] = (
        sent == planned
        and len(first) == planned
        and out["wait_s"]["p95"] <= MAX_WAIT_P95_S
        and lag <= MAX_LAG_S
    )
    if first:
        begin = min(r["planned"] for r in first.values())
        out["jobs_per_s"] = round(len(first) / (max(r["t"] for r in first.values()) - begin), 1)
    return out


def runs_per_job(rows: list[dict]) -> dict[int, int]:
    counts: dict[int, int] = defaultdict(int)
    for r in rows:
        counts[r["job"]] += r["e"] == "start"
    return dict(counts)


def overlapping_books(rows: list[dict]) -> int:
    """Books for which a job started while another job of the same book was running."""
    running: dict[str, int] = defaultdict(int)
    found = set()
    for r in sorted(rows, key=lambda r: (r["t"], r["e"] == "start")):
        if r["e"] == "start":
            if running[r["book"]] > 0:
                found.add(r["book"])
            running[r["book"]] += 1
        else:
            running[r["book"]] -= 1
    return len(found)


def after_kill(before: list[dict], rows: list[dict], killed_at: float, total: int) -> dict:
    """What became of the jobs of a killed worker. `before` holds the rows up to the kill."""
    ended_before = {r["job"] for r in before if r["e"] == "end"}
    running = {r["job"] for r in before if r["e"] == "start"} - ended_before
    ended = {r["job"] for r in rows if r["e"] == "end"}
    again: dict[int, float] = {}
    waited: dict[int, float] = {}
    for r in rows[len(before) :]:
        if r["e"] == "start":
            (again if r["job"] in running else waited).setdefault(r["job"], r["t"] - killed_at)
    return {
        "running_at_kill": len(running),
        "running_run_again": len(again),
        "run_again_after_s": summary(list(again.values()), 1),
        "waiting_at_kill": total - len(running) - len(ended_before),
        "waiting_started": len(waited),
        "waiting_started_after_s": summary(list(waited.values()), 1),
        "waiting_started_after_max_s": round(max(waited.values()), 1) if waited else None,
        "never_finished": total - len(ended),
    }


def held_rate(steps: list[dict], queue: str, repeats: int) -> float:
    """The highest rate that this queue kept up with in every repeat; 0 if none."""
    good: dict[float, int] = defaultdict(int)
    for s in steps:
        good[s["rate"]] += s["part"] == "ramp" and s["queue"] == queue and s["keeps_up"]
    return max((rate for rate, n in good.items() if n >= repeats), default=0)


def limits(steps: list[dict], repeats: int, postgres: str = "postgres") -> dict:
    """Limits 1 to 3 of PREREG-419.md; `steps` are the result lines of the measured run."""
    search = {}
    for queue in (postgres, "redis"):
        p95 = [
            s["probe"]["search_s"]["p95"]
            for s in steps
            if s["part"] == "ramp" and s["queue"] == queue and s["rate"] == 100
        ]
        search[queue] = median(p95) if len(p95) == repeats else None
    pg, redis = search[postgres], search["redis"]
    history = [s["keeps_up"] for s in steps if s["part"] == "history" and s["queue"] == postgres]
    held = {q: held_rate(steps, q, repeats) for q in (postgres, "redis")}
    return {
        "held_rate": held,
        "search_p95_s": search,
        "limit_1_rate": held[postgres] >= 100,
        "limit_2_search": pg is not None
        and redis is not None
        and pg <= redis + max(0.2 * redis, 0.010),
        "limit_3_history": len(history) == repeats and all(history),
    }


def machine_busy(step: dict) -> bool:
    """The PC, not the queue, held the step back: the driver was late without using its processors.

    Lateness is taken before a send or a search starts, so no queue or database can cause it. A
    driver near its own limit is late for its own reasons, which is a result and not repeated.
    """
    if step["rate"] <= 100 and step["cpu"]["driver"] >= DRIVER_BUSY:
        return True  # never needs that much at this rate: the PC starved it (PREREG-419.md)
    late = [step["producer"]["send_late_s"], step["probe"]["late_s"]]
    return step["cpu"]["driver"] < DRIVER_BUSY and max(x["p95"] for x in late) > MAX_LATE_P95_S
