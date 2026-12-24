"""Pure helpers: what the job logs say (#419). No queue and no database, so CI can test them."""

from __future__ import annotations

from collections import defaultdict

MAX_WAIT_P95_S = 1.0
MAX_LAG_S = 5.0
P99_MIN = 1000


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
