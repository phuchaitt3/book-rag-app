"""Pure helpers of the index-settings test (#521): the settings and the rules of PREREG-521.md.

No database, no network and no numpy here, so the unit tests run in CI.
"""

from __future__ import annotations

from collections.abc import Callable
from itertools import product

EFS = (40, 100, 200, 400)
ORDERS = ("strict_order", "relaxed_order")
INDEX_CASES = ("B", "C")  # the cases in which the vector index may be forced
SCREEN_RECALL = 0.97
INLINE_FACTOR = 0.5
CANDIDATES = ("index", "inline")
CHOSEN = (40, "relaxed_order")  # what `choose_index` picked from the two screening runs
CAPACITY_FACTOR = 3.0


def index_settings() -> list[tuple[int, str]]:
    return list(product(EFS, ORDERS))


def label(ef: int, order: str) -> str:
    return f"ef{ef}-{order.removesuffix('_order')}"


def tune_sql(ef: int, order: str) -> list[str]:
    """Runs after the app's own `strict_order`, so the last value counts."""
    return [f"SET LOCAL hnsw.ef_search = {ef}", f"SET LOCAL hnsw.iterative_scan = {order}"]


def choose_index(sizes: dict[int, dict]) -> str | None:
    """The index candidate: good enough in B and C at every size, then the cheapest at the largest.

    `sizes[chunks]["index"][label][case]` holds `recall_mean` and `postgres_ms`.
    """
    largest = sizes[max(sizes)]["index"]
    good = [
        name
        for name in largest
        if all(
            s["index"][name][case]["recall_mean"] >= SCREEN_RECALL
            for s in sizes.values()
            for case in INDEX_CASES
        )
    ]
    return min(
        good,
        key=lambda name: sum(largest[name][case]["postgres_ms"] for case in INDEX_CASES),
        default=None,
    )


def forced_cases(sizes: dict[int, dict], name: str) -> list[str]:
    """The cases in which the chosen setting costs less than the exact read at every size."""
    return [
        case
        for case in INDEX_CASES
        if all(
            s["index"][name][case]["postgres_ms"] < s["exact"][case]["postgres_ms"]
            for s in sizes.values()
        )
    ]


def inline_goes_on(sizes: dict[int, dict]) -> bool:
    return all(
        s["inline"]["C"]["postgres_ms"] <= INLINE_FACTOR * s["exact"]["C"]["postgres_ms"]
        for s in sizes.values()
    )


# ---------------------------------------------------------------- the rule of the full run


def agree(values: list[bool | None]) -> bool | None:
    """True or False when all say the same; None when they differ or one is undecided."""
    return values[0] if len(set(values)) == 1 else None


def every(values: list[bool | None]) -> bool | None:
    """Whether it holds at every size: one False settles it, an undecided size leaves it open."""
    return False if False in values else (None if None in values else True)


def capacity_fixed(mine: dict, qdrant: dict) -> bool | None:
    """Qdrant's highest rate is less than 3 times that of the candidate, in its slowest case.

    A rate that is only a lower bound ("at_least") decides only what a higher one could not undo.
    """
    # A tie goes to the case with the higher p95 at 5 searches a second, as in #491.
    case = min(
        mine["rates"],
        key=lambda c: (mine["rates"][c]["held"], -mine["cases"][c]["total"]["p95_ms"]),
    )
    own, other = mine["rates"][case], qdrant["rates"][case]
    if other["held"] < CAPACITY_FACTOR * own["held"]:
        return None if other["at_least"] else True
    return None if own["at_least"] else False


def judge(
    copies: dict[str, list[dict]],
    qdrant: dict[str, list[dict]],
    misses: Callable[[dict], list[str]],
) -> dict:
    """The outcome per candidate and which one ships.

    `copies[size]` holds per copy the results of each candidate, `qdrant[size]` those of the Qdrant
    arm of #491; `misses` names the targets that one result misses.
    """
    out: dict = {}
    for name in CANDIDATES:
        need = {s: agree([not misses(c[name]) for c in runs]) for s, runs in copies.items()}
        capacity = {
            s: agree([capacity_fixed(c[name], q) for c, q in zip(runs, qdrant[s], strict=True)])
            for s, runs in copies.items()
        }
        out[name] = {
            "need": need,
            "capacity": capacity,
            "misses": {s: [misses(c[name]) for c in runs] for s, runs in copies.items()},
            "fixes_need": every(list(need.values())),
            "fixes_capacity": every(list(capacity.values())),
        }

    def cost(name: str) -> float:
        largest = copies[max(copies, key=int)]
        return sum(x["cpu"]["postgres_ms"] for c in largest for x in c[name]["cases"].values())

    good = [name for name in CANDIDATES if out[name]["fixes_need"]]
    return {**out, "ships": min(good, key=cost, default=None)}
