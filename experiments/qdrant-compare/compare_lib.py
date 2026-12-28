"""Pure helpers of the Qdrant comparison (#491): rate steps, tuning choice and the switching rule.

No database, no network and no numpy here, so the unit tests run in CI. The rule and its reasons
are in PREREG-491.md; `bench_lib.py` of the pgvector scale test (#418) supplies the targets.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Sequence

from bench_lib import JUDGED_CASES, MAX_P95_MS, MIN_RECALL, Book, misses, percentile

BASE_QPS = 5  # the rate of the judged latency run
RATES = (10, 14, 20, 28, 40, 57, 80, 113, 160, 226, 320)  # searches a second, about 1.4x apart
RATE_SECONDS = 30.0
RATE_GRACE_S = 1.0
MIN_FINISHED = 0.95
DRIVER_LIMIT = 0.9  # of one core: above it the driver, not the store, may set the rate
EF_CHOICES = (64, 128, 256, 512)
CAPACITY_FACTOR = 3.0
ARMS = ("postgres", "qdrant")
# The app's vector index, as `build_indexes` of the pgvector scale test makes it; a test compares.
HNSW_SQL = (
    "CREATE INDEX ix_chunks_embedding_hnsw ON chunks USING hnsw "
    "(embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64)"
)


async def open_loop(
    call: Callable[[int], Awaitable[bool]],
    due: Sequence[float],
    limit_s: float,
    start: float | None = None,
) -> tuple[list[float], list[float], int]:
    """Start search `i` at `due[i]` seconds after `start`, whether or not earlier ones are done.

    Returns the times of the finished searches, the ages of those cut at `limit_s`, and the errors;
    `call` returns False for a failed search. Times count from the planned start.
    """
    start = time.perf_counter() if start is None else start
    finished: list[float] = []
    errors = 0

    async def one(i: int) -> None:
        nonlocal errors
        good = await call(i)
        if good:
            finished.append((time.perf_counter() - start - due[i]) * 1000)
        else:
            errors += 1

    tasks: list[asyncio.Task[None]] = []
    for i in range(len(due)):
        now = time.perf_counter() - start
        if now >= limit_s:
            break
        # Also when late: gives the running searches a turn.
        await asyncio.sleep(max(0.0, due[i] - now))
        tasks.append(asyncio.create_task(one(i)))
    pending = set(tasks)
    left = limit_s - (time.perf_counter() - start)
    if pending and left > 0:
        _, pending = await asyncio.wait(pending, timeout=left)
    done = {i for i, task in enumerate(tasks) if task.done()}
    cut = [(limit_s - due[i]) * 1000 for i in range(len(due)) if i not in done]
    result = list(finished), cut, errors
    for task in pending:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    return result


def cpu_list(text: str) -> set[int]:
    """Linux's way to write processors: "0-1", "0,2" or "0-1,4"."""
    out: set[int] = set()
    for part in text.strip().split(","):
        first, _, last = part.partition("-")
        out |= set(range(int(first), int(last or first) + 1))
    return out


def split_processors(siblings: dict[int, str]) -> tuple[set[int], set[int]]:
    """(senders, stores): half of the physical cores each, never a core shared by both.

    `siblings` gives for each usable processor the ones on the same core, itself included.
    """
    cores = sorted({tuple(sorted(cpu_list(s) & siblings.keys())) for s in siblings.values()})
    if len(cores) < 2:
        raise ValueError(f"one physical core cannot be shared out: {siblings}")
    half = len(cores) // 2
    return {c for core in cores[:half] for c in core}, {c for core in cores[half:] for c in core}


def rate_row(
    qps: float, planned: int, finished_ms: list[float], cut_ms: list[float], errors: int, cpu: float
) -> dict:
    """One rate step. Times count from the planned start, so a late driver is not hidden.

    `cut_ms` are the ages of the searches still running when the step ended. They count in p95 at
    that age, which is less than they would have taken.
    """
    times = finished_ms + cut_ms
    p95 = percentile(times, 0.95) if times else None
    share = len(finished_ms) / planned
    holds = p95 is not None and p95 <= MAX_P95_MS and not errors and share >= MIN_FINISHED
    return {
        "qps": qps,
        "planned": planned,
        "finished_in_time": len(finished_ms),
        "errors": errors,
        "p50_ms": round(percentile(times, 0.5), 1) if times else None,
        "p95_ms": round(p95, 1) if p95 is not None else None,
        "driver_cpu": round(cpu, 3),
        "holds": holds,
    }


def highest_rate(rows: list[dict], base_passed: bool) -> dict:
    """The highest rate that held, and whether it is only a lower bound.

    It is "at least" when every step held, or when the driver used over 90% of a core in the step
    that failed: then the driver may be what failed. Without a measured step there is no answer.
    """
    held: float | None = None
    at_least = True
    for row in rows:
        if not row["holds"]:
            at_least = row["driver_cpu"] > DRIVER_LIMIT
            if held is None:
                held = BASE_QPS if base_passed else 0
            break
        held = row["qps"]
    return {"held": held, "at_least": at_least}


def choose_ef(recalls: dict[int, dict[str, float]]) -> tuple[int, bool]:
    """The first search effort with recall 0.95 in A, B and C, else the largest one tried."""
    for ef in EF_CHOICES:
        if ef in recalls and all(recalls[ef][case] >= MIN_RECALL for case in JUDGED_CASES):
            return ef, True
    return max(recalls), False


def split_books(books: list[Book], n: int, parts: int) -> tuple[list[Book], dict[int, int]]:
    """The last `n` books cut into `parts` "tiny" ones each, and the old index of each tiny book.
    The chunks stay where they are; only the books they belong to change."""
    out, parent = books[: len(books) - n], {}
    for b in books[len(books) - n :]:
        for j in range(parts):
            start, end = b.size * j // parts, b.size * (j + 1) // parts
            parent[len(out)] = b.index
            out.append(Book(len(out), "tiny", end - start, 0, b.start + start))
    return out, parent


def split_held(held: dict[int, list[int]], tuning: int) -> tuple[dict, dict]:
    """(tuning, measured): the first `tuning` held-back queries of each book, and the rest."""
    return (
        {b: rows[:tuning] for b, rows in held.items()},
        {b: rows[tuning:] for b, rows in held.items()},
    )


def _case_misses(arm: dict, case: str) -> bool:
    """Whether one arm misses a target in one case; `misses` starts each line with the case."""
    return any(line.startswith(f"{case}:") for line in misses(arm))


def measured(step: dict) -> bool:
    """Everything the rule needs is there for both stores."""
    return all(
        case in step.get(arm, {}).get("cases", {})
        and step[arm].get("rates", {}).get(case, {}).get("held") is not None
        for arm in ARMS
        for case in JUDGED_CASES
    )


def capacity(step: dict) -> dict:
    """R2 for one copy: the rates in the case where Postgres is slowest."""
    pg, qd = step["postgres"], step["qdrant"]
    # A tie goes to the case with the higher p95 at 5 searches a second.
    slowest = min(
        JUDGED_CASES,
        key=lambda c: (pg["rates"][c]["held"], -pg["cases"][c]["total"]["p95_ms"]),
    )
    mine, theirs = pg["rates"][slowest], qd["rates"][slowest]
    enough = theirs["held"] > 0 and theirs["held"] >= CAPACITY_FACTOR * mine["held"]
    # An "at least" rate of Postgres decides nothing. One of Qdrant can only prove enough.
    unknown = mine["at_least"] or (theirs["at_least"] and not enough)
    return {
        "case": slowest,
        "postgres": mine,
        "qdrant": theirs,
        "holds": None if unknown else enough,
    }


def _in_both(values: list[bool | None]) -> bool | None:
    """True or False when all copies agree; None when they differ or one is undecided."""
    return values[0] if len(set(values)) == 1 else None


def judge_switch(copies: list[dict], sizes: list[str]) -> dict[str, dict]:
    """The outcome per size by the rule of PREREG-491.md; a condition counts only in both copies."""
    out: dict[str, dict] = {}
    for size in sizes:
        steps = [c["steps"].get(size, {}) for c in copies]
        stepped = [c.get("consistency", {}).get("in_step") for c in copies]
        if len(copies) < 2 or None in stepped or not all(measured(s) for s in steps):
            out[size] = {"outcome": "not decided", "why": "not measured in both copies"}
            continue
        qualifies = [
            bool(ok) and not misses(s["qdrant"]) for ok, s in zip(stepped, steps, strict=True)
        ]
        need = {
            case: _in_both(
                [
                    _case_misses(s["postgres"], case) and not _case_misses(s["qdrant"], case)
                    for s in steps
                ]
            )
            for case in JUDGED_CASES
        }
        caps = [capacity(s) for s in steps]
        r2 = _in_both([c["holds"] for c in caps])
        row = {
            "qualifies": qualifies,
            "r1_need": need,
            "r2_capacity": caps,
            "misses": {arm: [misses(s[arm]) for s in steps] for arm in ARMS},
        }
        qualified = _in_both(list(qualifies))
        if qualified is None:
            row |= {"outcome": "not decided", "why": "the copies disagree on qualifying"}
        elif not qualified:
            row |= {"outcome": "postgres stays", "why": "Qdrant does not qualify"}
        elif True in need.values() or r2:
            row |= {"outcome": "test the cheaper fix", "why": "a reason holds in both copies"}
        elif None in need.values() or r2 is None:
            row |= {"outcome": "not decided", "why": "a reason is undecided or differs"}
        else:
            row |= {"outcome": "postgres stays", "why": "no reason holds"}
        out[size] = row
    return out


def search_paths(telemetry: object) -> dict[str, int]:
    """Searches per path so far, summed over every segment in Qdrant's `/telemetry` answer."""
    paths = {
        "unfiltered_plain", "unfiltered_hnsw", "unfiltered_exact", "filtered_plain",
        "filtered_small_cardinality", "filtered_large_cardinality", "filtered_acorn",
        "filtered_exact",
    }  # fmt: skip
    out: dict[str, int] = {}

    def walk(node: object) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                if key in paths and isinstance(value, dict):
                    out[key] = out.get(key, 0) + int(value.get("count") or 0)
                else:
                    walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(telemetry)
    return out
