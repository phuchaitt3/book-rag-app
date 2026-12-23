"""Pure helpers of the BM25 design comparison (#423, ADR 0012): no database, no network.

`bm25_bench.py` measures; this module compares rankings and turns the measurements into the
verdicts of the ADR's pass criteria, so the thresholds live in one place and have tests.
Designs are named d1 (today's query), d2 (fixed query), d3 (word list), d4 (pg_textsearch).

Layout of the results the verdicts read (`results["steps"][<chunks>]`):
    cases[<case>][<design>]  latency summary (`p50_ms`, `calls`, `errors`), one search at a time
    rate[<design>]           latency summary at the fixed request rate, a mix of the cases;
                             its `cases[<case>]` holds the same per case
    equiv[<design>]          {"queries": n, "mismatches": m} against d1 (d2, d3)
    overlap[d4]              {"mean": share of d1's top 30 that d4 also returns}
    kw_disk_mb[<design>]     keyword-search disk
    add_book_s[<design>]     seconds to add one 250-chunk book
"""

from __future__ import annotations

import sys
from collections.abc import Hashable, Sequence
from pathlib import Path
from typing import Any

# In the Kaggle bundle the pgvector kernel's files sit next to this one; in the repository
# they sit in a sibling folder.
_SIBLING = Path(__file__).resolve().parent.parent / "pgvector-scale"
if _SIBLING.is_dir() and str(_SIBLING) not in sys.path:
    sys.path.append(str(_SIBLING))

from bench_lib import Book, cpu_info, layout, rows_needed, summarize  # noqa: E402, F401  (re-exported)

K = 30  # the app's candidate count per search leg
TIE_REL = 1e-6  # scores this close (relative) are equal: float sums in another order

DESIGNS = ("d1", "d2", "d3", "d4")

# ADR 0012, "Pass criteria" (set 2026-12-20, before any run).
ONE_BOOK_MS = 20.0
TEN_BOOKS_MS = 50.0
MIN_SPEEDUP = 3.0
MAX_GROWTH = 1.5
RATE_P95_MS = 150.0
MAX_DISK_RATIO = 2.0
MAX_ADD_RATIO = 2.0
D4_MIN_SPEEDUP = 2.0

ONE_BOOK_CASES = ("A",)  # one normal book
TEN_BOOK_CASES = ("B", "C")  # ten normal books; ten mid-size books


def interleave(per_book: Sequence[Sequence[Any]], limit: int) -> list[Any]:
    """The app's merge of per-book lists: rank 1 of every book, then rank 2, cut at `limit`."""
    merged: list[Any] = []
    for rank in range(limit):
        merged.extend(found[rank] for found in per_book if rank < len(found))
    return merged[:limit]


def same_top(
    ref_ids: Sequence[Hashable], got: Sequence[tuple[Hashable, float]], k: int = K
) -> bool:
    """Whether `got` (id, score) ranks like `ref_ids` over the first `k`; equal scores may swap.

    `got` should hold more than `k` rows, so a reference id that sits just below the cut of `got`
    is still found. A reference id may stand at another position if its score in `got` equals the
    score of the row that stands there.
    """
    ref = list(ref_ids)[:k]
    if len(got) < min(k, len(ref)):
        return False
    score = dict(got)
    for i, rid in enumerate(ref):
        if i >= len(got):
            return False
        gid, gscore = got[i]
        if rid == gid:
            continue
        if rid not in score:
            return False
        a, b = score[rid], gscore
        if abs(a - b) > TIE_REL * max(abs(a), abs(b), 1e-12):
            return False
    return len({gid for gid, _ in got[: len(ref)]}) == len(ref) and set(ref) <= set(score)


def top_overlap(ref_ids: Sequence[Hashable], got_ids: Sequence[Hashable], k: int = K) -> float:
    """Share of the reference top-k that the other list also holds (1.0 for an empty reference)."""
    ref = set(list(ref_ids)[:k])
    if not ref:
        return 1.0
    return len(ref & set(list(got_ids)[:k])) / len(ref)


def keyword_disk_mb(sizes: dict[str, float], design: str) -> float:
    """Keyword-search disk of one design from component sizes in MB.

    Components: `gin_tsv_bi` (the GIN index), `book_terms` (table and indexes), `tsv_bi_col` (the
    stored word lists), `postings` (design 3's table), `pgts_index` (design 4's index). Designs 1
    and 2 use the first three. Design 3 adds `postings`. Design 4 replaces the GIN index and
    `book_terms` with its own index and keeps the word lists, which its index is built from.
    """
    base = sizes["gin_tsv_bi"] + sizes["book_terms"] + sizes["tsv_bi_col"]
    if design in ("d1", "d2"):
        return base
    if design == "d3":
        return base + sizes["postings"]
    if design == "d4":
        return sizes["pgts_index"] + sizes["tsv_bi_col"]
    raise ValueError(design)


def _p50(step: dict[str, Any], case: str, design: str) -> float | None:
    cell = step.get("cases", {}).get(case, {}).get(design)
    return cell.get("p50_ms") if cell else None


def _verdict(passed: bool | None, value: Any, limit: Any) -> dict[str, Any]:
    return {"pass": passed, "value": value, "limit": limit}


def evaluate(
    results: dict[str, Any], small: str, large: str
) -> dict[str, dict[str, dict[str, Any]]]:
    """Verdicts per criterion ("1" to "7") and design. `pass` is None when it cannot be decided
    here (missing numbers, or criterion 5's fused Hit@5, which needs the question set)."""
    steps = results["steps"]
    s, big = steps.get(small, {}), steps.get(large, {})
    out: dict[str, dict[str, dict[str, Any]]] = {str(i): {} for i in range(1, 8)}
    for d in DESIGNS:
        # 1: medians at the larger size, and the speed-up over d1 in each of the three cases
        one = [_p50(big, c, d) for c in ONE_BOOK_CASES]
        ten = [_p50(big, c, d) for c in TEN_BOOK_CASES]
        if None in one + ten:
            out["1"][d] = _verdict(None, None, None)
        else:
            speed: list[float] = []
            for c in (*ONE_BOOK_CASES, *TEN_BOOK_CASES):
                base, own = _p50(big, c, "d1"), _p50(big, c, d)
                if base and own:
                    speed.append(base / own)
            slowest = min(speed) if len(speed) == len(ONE_BOOK_CASES + TEN_BOOK_CASES) else None
            worst_one = max(v for v in one if v is not None)
            worst_ten = max(v for v in ten if v is not None)
            ok = worst_one <= ONE_BOOK_MS and worst_ten <= TEN_BOOKS_MS
            if d != "d1":
                ok = ok and slowest is not None and slowest >= MIN_SPEEDUP
            out["1"][d] = _verdict(
                ok,
                {
                    "one_book_ms": worst_one,
                    "ten_books_ms": worst_ten,
                    "min_speedup": None if d == "d1" or slowest is None else round(slowest, 1),
                },
                {
                    "one_book_ms": ONE_BOOK_MS,
                    "ten_books_ms": TEN_BOOKS_MS,
                    "min_speedup": MIN_SPEEDUP,
                },
            )
        # 2: growth of the median from the smaller to the larger size
        growth = {}
        for c in (*ONE_BOOK_CASES, *TEN_BOOK_CASES):
            a, b = _p50(s, c, d), _p50(big, c, d)
            if a and b:
                growth[c] = round(b / a, 2)
        out["2"][d] = _verdict(
            max(growth.values()) <= MAX_GROWTH if len(growth) == 3 else None, growth, MAX_GROWTH
        )
        # 3: p95 of each judged case at the fixed rate (the big book has no limit), and errors
        rate = big.get("rate", {}).get(d, {})
        judged = (*ONE_BOOK_CASES, *TEN_BOOK_CASES)
        p95 = {c: rate.get("cases", {}).get(c, {}).get("p95_ms") for c in judged}
        measured = [v for v in p95.values() if v is not None]
        rate_ok = None
        if rate.get("errors") or any(v > RATE_P95_MS for v in measured):
            rate_ok = False
        elif len(measured) == len(judged):
            rate_ok = True
        out["3"][d] = _verdict(
            rate_ok,
            None
            if not rate
            else {**{f"p95_{c}_ms": v for c, v in p95.items()}, "errors": rate["errors"]},
            {"p95_ms": RATE_P95_MS, "errors": 0},
        )
        # 4: same top 30 as d1 (designs 2 and 3), at both sizes
        if d in ("d2", "d3"):
            eq = [x.get("equiv", {}).get(d) for x in (s, big)]
            out["4"][d] = _verdict(
                None if None in eq else all(e["mismatches"] == 0 and e["queries"] > 0 for e in eq),
                None if None in eq else [e["mismatches"] for e in eq],
                0,
            )
        # 5: d4's overlap with d1's top 30; the Hit@5 half is measured elsewhere
        if d == "d4":
            ov = big.get("overlap", {}).get("d4")
            out["5"][d] = _verdict(None, None if not ov else ov.get("mean"), "Hit@5 within 1 point")
        # 6 and 7: ratios to d1 at the larger size
        disk = big.get("kw_disk_mb", {})
        if d in disk and "d1" in disk:
            out["6"][d] = _verdict(
                disk[d] / disk["d1"] <= MAX_DISK_RATIO,
                round(disk[d] / disk["d1"], 2),
                MAX_DISK_RATIO,
            )
        add = big.get("add_book_s", {})
        if d in add and "d1" in add:
            out["7"][d] = _verdict(
                add[d] / add["d1"] <= MAX_ADD_RATIO, round(add[d] / add["d1"], 2), MAX_ADD_RATIO
            )
    return out


def winner(
    verdicts: dict[str, dict[str, dict[str, Any]]], results: dict[str, Any], large: str
) -> str:
    """The ADR's rule: d2 if it passes all; else d3; d4 replaces either only if it passes all and is
    at least 2 times faster in the ten-book cases at the larger size; else the owner decides."""

    def state(d: str) -> bool | None:
        cells = [v[d]["pass"] for v in verdicts.values() if d in v]
        if False in cells:
            return False
        return None if None in cells else True

    big = results["steps"].get(large, {})

    def faster(d: str, than: str) -> bool | None:
        ratios: list[float] = []
        for c in TEN_BOOK_CASES:
            a, b = _p50(big, c, than), _p50(big, c, d)
            if a is None or b is None:
                return None
            ratios.append(a / b)
        return all(r >= D4_MIN_SPEEDUP for r in ratios)

    base = None
    for d in ("d2", "d3"):
        if state(d) is None:
            return f"undecided: {d} has missing numbers"
        if state(d) is True:
            base = d
            break
    if base is None:
        return "none passes: the result goes to the owner"
    if state("d4") is True and faster("d4", base):
        return "d4 (pg_textsearch)"
    if state("d4") is None:
        return f"{base}, unless d4 passes its open criteria"
    return base
