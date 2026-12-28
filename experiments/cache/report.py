"""Tables and the decision of PREREG-513.md, from the raw rows of driver.py (#513).

python experiments/cache/report.py experiments/cache/results/full.jsonl
"""

from __future__ import annotations

import hashlib
import json
import math
import random
import statistics
import sys
from collections import defaultdict
from collections.abc import Sequence
from pathlib import Path
from typing import Any

Row = dict[str, Any]
KINDS, STORES = ("vector", "search", "answer"), ("memory", "postgres", "redis")
RATES = (0.0, 0.1, 0.3, 0.5)
MIN_SHARE, MIN_SECONDS, BUILD_RATE = 0.05, 0.1, 0.10
READ_P95_S = 0.010
REMEMBERED_S = 0.1
# What the reranker adds to a search on the laptop (docs/benchmarks/e2e-real-model.md, medians
# 0.116 s to 2.827 s). Another machine, so what follows from it is an estimate.
RERANKER_S = 2.7
CUTOFFS = [round(0.80 + i / 100, 2) for i in range(20)]
WRONG_SEEN, WRONG_UPPER, RECOGNISED = 0.01, 0.05, 0.50


def traffic(n: int, rate: float, rng: random.Random) -> list[tuple[int, bool]]:
    """`n` requests as (question number, is a repeat); a repeat is a random earlier request."""
    repeats = set(rng.sample(range(1, n), round(n * rate)))
    plan: list[tuple[int, bool]] = []
    new = 0
    for i in range(n):
        if i in repeats:
            plan.append((rng.choice(plan)[0], True))
        else:
            plan.append((new, False))
            new += 1
    return plan


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    p, d = k / n, 1 + z * z / n
    mid, half = p + z * z / (2 * n), z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return max(0.0, (mid - half) / d), min(1.0, (mid + half) / d)


def quantile(values: Sequence[float], q: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, math.ceil(q * len(ordered)) - 1)]


def hit_time(row: Row, kind: str) -> float:
    """What is left to do when the item is in the cache, without the read itself."""
    if kind == "vector":
        return float(row["ttft"] - row["embed"])
    if kind == "search":
        return float(row["ttft"] - row["until_answer"])
    return float(row["jobs"])


def model_seconds(row: Row, kind: str) -> float:
    """Model work that a hit saves."""
    saved = float(row["embed"])
    if kind == "answer":
        saved += row.get("model_total", 0.0)
    return saved


def means(
    rows: Sequence[Row], kind: str, cost: Row, remembered: float | None
) -> tuple[float, float, float]:
    """Mean first-token seconds of a new question, a repeat without the cache, and a hit."""
    new = statistics.fmean(r["ttft"] for r in rows)
    repeat, hit = new, statistics.fmean(hit_time(r, kind) for r in rows) + cost["read"]
    if remembered is not None:
        faster = statistics.fmean(r["first"] for r in rows) - remembered
        repeat -= faster
        hit -= faster if kind != "answer" else 0.0
    return new, repeat, hit


def saved_at(mean: tuple[float, float, float], cost: Row, rate: float) -> tuple[float, float]:
    new, repeat, hit = mean
    base = rate * repeat + (1 - rate) * new
    saved = rate * (repeat - hit) - (1 - rate) * (cost["miss"] + cost["write"])
    return saved, saved / base


def saving(
    rows: Sequence[Row], kind: str, cost: Row, rate: float, remembered: float | None = None
) -> tuple[float, float]:
    """(mean seconds saved per request, share of the mean without a cache). `remembered` is the
    first-token time of a repeat whose prompt the model server still holds."""
    return saved_at(means(rows, kind, cost, remembered), cost, rate)


def pays_from(
    rows: Sequence[Row], kind: str, cost: Row, remembered: float | None = None
) -> float | None:
    """The lowest repeat rate (in 0.1% steps) at which the cache pays, or None."""
    mean = means(rows, kind, cost, remembered)  # once, not per step: the interval calls this often
    for step in range(1001):
        seconds, share = saved_at(mean, cost, step / 1000)
        if seconds >= MIN_SECONDS and share >= MIN_SHARE:
            return step / 1000
    return None


def interval(
    rows: Sequence[Row], kind: str, cost: Row, remembered: float | None = None, draws: int = 500
) -> tuple[float, float]:
    """95% bootstrap interval over the questions; never paying counts as above 100%."""
    rng = random.Random(513)
    found = []
    for _ in range(draws):
        rate = pays_from(rng.choices(rows, k=len(rows)), kind, cost, remembered)
        found.append(math.inf if rate is None else rate)
    return quantile(found, 0.025), quantile(found, 0.975)


def store_costs(rows: Sequence[Row]) -> dict[tuple[str, str], Row]:
    costs: dict[tuple[str, str], Row] = {}
    for kind in KINDS:
        mine = [r for r in rows if r["part"] == "stores" and r["accepted"] and r["kind"] == kind]
        for store in STORES if mine else ():
            cost: Row = {
                op: statistics.mean(r[store][op] for r in mine) for op in ("read", "miss", "write")
            }
            cost["read_p95"] = quantile([r[store]["read"] for r in mine], 0.95)
            cost["write_p95"] = quantile([r[store]["write"] for r in mine], 0.95)
            cost["not_found"] = sum(not r[store]["found"] for r in mine)
            costs[kind, store] = cost
    for r in rows:
        if r["part"] == "store_size" and (r["kind"], r["store"]) in costs:
            costs[r["kind"], r["store"]] |= {k: r[k] for k in ("value_bytes", "bytes_per_entry")}
    return costs


def simulate(rows: Sequence[Row], kind: str | None, cost: Row, rate: float) -> Row:
    rng = random.Random(513)
    drawn: dict[int, Row] = {}
    times, saved = [], 0.0
    for who, repeat in traffic(1000, rate, rng):
        row = drawn.setdefault(who, rng.choice(rows))
        if kind is None:
            times.append(row["ttft"])
        elif repeat:
            times.append(hit_time(row, kind) + cost["read"])
            saved += model_seconds(row, kind)
        else:
            times.append(row["ttft"] + cost["miss"] + cost["write"])
    return {
        "mean": statistics.mean(times),
        "median": statistics.median(times),
        "p95": quantile(times, 0.95),
        "model_s_saved": saved,
    }


def half(source: str) -> int:
    return hashlib.sha256(source.encode()).digest()[0] % 2


def similar_wording(rows: Sequence[Row]) -> Row:
    """Each half is judged at the cut-off chosen on the other half; errors are added up."""
    by: dict[tuple[str, int], list[float]] = defaultdict(list)
    for r in rows:
        by[r["pair"], half(r["source"])].append(r["similarity"])

    def share(pair: str, side: int, cutoff: float) -> float:
        values = by[pair, side]
        return sum(v >= cutoff for v in values) / len(values)

    chosen: dict[int, float | None] = {}
    for side in (0, 1):
        fits = (
            c for c in CUTOFFS if all(share(p, side, c) <= WRONG_SEEN for p in ("ordinary", "hard"))
        )
        chosen[side] = next(fits, None)
    result: Row = {"chosen": chosen, "passes": None not in chosen.values()}
    for pair in ("same", "ordinary", "hard"):
        k = n = 0
        for side in (0, 1):
            cutoff = chosen[1 - side]
            n += len(by[pair, side])
            k += 0 if cutoff is None else sum(v >= cutoff for v in by[pair, side])
        low, high = wilson(k, n)
        result[pair] = {"matched": k, "of": n, "low": low, "high": high}
        if pair == "same":
            result["passes"] &= k / n >= RECOGNISED
        else:
            result["passes"] &= k / n <= WRONG_SEEN and high <= WRONG_UPPER
    result["table"] = [
        (c, *(sum(v >= c for s in (0, 1) for v in by[p, s]) for p in ("same", "ordinary", "hard")))
        for c in CUTOFFS
    ]
    return result


def check_replay(rows: Sequence[Row], steps: Sequence[Row], cost: Row) -> Row:
    by_id = {r["id"]: r for r in steps}
    real, computed = [], []
    for r in rows:
        base = by_id[r["id"]]
        real.append(r["ttft"])
        computed.append(
            hit_time(base, "search") + cost["read"]
            if r["repeat"]
            else base["ttft"] + cost["miss"] + cost["write"]
        )
    a, b = statistics.mean(real), statistics.mean(computed)
    wrong_hits = sum(r["hit"] != r["repeat"] for r in rows)
    return {"real": a, "computed": b, "off_by": a / b - 1, "n": len(real), "wrong_hits": wrong_hits}


def ms(seconds: float) -> str:
    return f"{seconds * 1000:.1f}"


def main() -> None:
    lines = Path(sys.argv[1]).read_text(encoding="utf-8").splitlines()
    rows: list[Row] = [json.loads(x) for x in lines]
    pairs = [r for r in rows if r["part"] == "similar"]
    if pairs:
        s = similar_wording(pairs)
        print("SIMILAR WORDING passes:", s["passes"], "cut-offs:", s["chosen"])
        for pair in ("same", "ordinary", "hard"):
            print(" ", pair, s[pair])
        print("  cut-off, same, ordinary, hard at or above it")
        for line in s["table"]:
            print("  ", *line)
    costs = store_costs(rows)
    if costs:
        print("\nSTORES, ms: read mean/p95, miss, write mean/p95; bytes value/entry; not found")
        for (kind, store), c in costs.items():
            print(
                f"  {kind:7}{store:9} {ms(c['read'])}/{ms(c['read_p95'])}  {ms(c['miss'])}  "
                f"{ms(c['write'])}/{ms(c['write_p95'])}  {c['value_bytes']:.0f}/"
                f"{c['bytes_per_entry']:.0f}  {c['not_found']}  "
                f"{'ok' if c['read_p95'] <= READ_P95_S else 'TOO SLOW'}"
            )
    steps = [r for r in rows if r["part"] == "steps" and r["accepted"]]
    if steps:
        refused = [r for r in steps if r["refused"]]
        print(f"\nSTEPS: {len(steps)} questions, {len(refused)} refused, ", end="")
        print(sum(r["failed"] for r in steps), "failed; ms mean / median / p95")
        for name in ("jobs", "embed", "search", "first", "ttft", "model_total", "load_s"):
            values = [r[name] for r in steps if name in r]
            if values:
                print(
                    f"  {name:12}{ms(statistics.mean(values)):>9}{ms(statistics.median(values)):>9}"
                    f"{ms(quantile(values, 0.95)):>9}  n={len(values)}"
                )
    if steps and costs:
        plain = [r for r in rows if r["part"] == "replay-plain" and r["accepted"] and r["repeat"]]
        held = [r["first"] for r in plain if (r.get("prompt_s") or 1.0) < REMEMBERED_S]
        cases: dict[str, float | None] = {"forgotten": None}
        if held:
            cases["remembered"] = statistics.mean(held)
            print(
                f"  prompt remembered in {len(held)} of {len(plain)} repeats without a cache: ",
                end="",
            )
            print(f"first token {ms(statistics.mean(held))} ms")
        for case, first in cases.items():
            print(f"  PROMPT {case}: pays from a repeat rate of (95% interval); saved at 10%")
            for (kind, store), c in costs.items():
                rate = pays_from(steps, kind, c, first)
                low, high = interval(steps, kind, c, first)
                seconds, share = saving(steps, kind, c, BUILD_RATE, first)
                print(
                    f"   {kind:7}{store:9} {'never' if rate is None else f'{rate:.1%}'} "
                    f"({low:.1%} to {high:.1%}); {ms(seconds)} ms, {share:.1%}"
                    f"{'  PAYS' if rate is not None and rate <= BUILD_RATE else ''}"
                )
        print(f"  ESTIMATE, reranker on (+{RERANKER_S} s, Redis): pays from")
        slower = [
            r | {"until_answer": r["until_answer"] + RERANKER_S, "ttft": r["ttft"] + RERANKER_S}
            for r in steps
        ]
        for case, first in cases.items():
            for kind in KINDS:
                rate = pays_from(slower, kind, costs[kind, "redis"], first)
                print(f"   {case} {kind:7} {'never' if rate is None else f'{rate:.1%}'}")
        print("  1,000 COMPUTED REQUESTS (Redis): rate, option, mean/median/p95 ms, model s saved")
        print("  (over 1,000 requests, so the last figure is also ms per request)")
        for rate_ in RATES:
            for kind_ in (None, *KINDS):
                t = simulate(steps, kind_, costs.get((kind_ or "vector", "redis"), {}), rate_)
                print(
                    f"   {rate_:.0%} {kind_ or 'none':7} {ms(t['mean'])}/{ms(t['median'])}/"
                    f"{ms(t['p95'])}  {t['model_s_saved']:.0f}"
                )
    again = [r for r in rows if r["part"] == "replay" and r["accepted"]]
    if again and steps and costs:
        print("\nREPLAY", check_replay(again, steps, costs["search", "redis"]))
    kept = [r for r in rows if "accepted" in r]
    print(f"\nrejected rows: {sum(not r['accepted'] for r in kept)} of {len(kept)}")
    for r in rows:
        if r["part"] in ("models", "store_failures", "setup"):
            print(r)


if __name__ == "__main__":
    main()
