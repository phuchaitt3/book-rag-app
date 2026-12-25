"""Pure helpers of the index-settings screening (#521): the settings and the rule of PREREG-521.md.

No database, no network and no numpy here, so the unit tests run in CI.
"""

from __future__ import annotations

from itertools import product

EFS = (40, 100, 200, 400)
ORDERS = ("strict_order", "relaxed_order")
INDEX_CASES = ("B", "C")  # the cases in which the vector index may be forced
SCREEN_RECALL = 0.97
INLINE_FACTOR = 0.5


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
