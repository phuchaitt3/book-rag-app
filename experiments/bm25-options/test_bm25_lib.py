"""Tests of the pure helpers of the BM25 comparison (#423): rankings and the ADR's verdicts."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import bm25_lib as lib


def test_interleave_takes_rank_one_of_every_book_first() -> None:
    assert lib.interleave([["a1", "a2"], ["b1"], ["c1", "c2", "c3"]], 5) == [
        "a1", "b1", "c1", "a2", "c2",
    ]  # fmt: skip


def test_same_top_accepts_equal_scores_in_another_order() -> None:
    got = [("x", 2.0), ("y", 2.0), ("z", 1.0), ("w", 0.5)]
    assert lib.same_top(["y", "x", "z"], got)
    assert lib.same_top(["x", "y", "z"], got)


def test_same_top_rejects_a_different_order_or_a_missing_id() -> None:
    got = [("x", 2.0), ("y", 1.5), ("z", 1.0)]
    assert not lib.same_top(["y", "x", "z"], got)
    assert not lib.same_top(["x", "y", "q"], got)
    assert not lib.same_top(["x", "y", "z"], got[:2])


def test_same_top_finds_a_tied_id_just_below_the_cut() -> None:
    got = [("a", 3.0), ("b", 2.0), ("c", 1.0), ("d", 1.0)]
    assert lib.same_top(["a", "b", "d"], got, k=3)


def test_same_top_tolerates_float_noise_but_not_a_real_gap() -> None:
    assert lib.same_top(["p", "q"], [("q", 1.0), ("p", 1.0 + 1e-9)])
    assert not lib.same_top(["p", "q"], [("q", 1.0), ("p", 1.001)])


def test_top_overlap() -> None:
    assert lib.top_overlap(["a", "b", "c", "d"], ["d", "x", "a", "y"], k=4) == 0.5
    assert lib.top_overlap([], ["a"]) == 1.0


def test_keyword_disk_counts_what_each_design_keeps() -> None:
    sizes = {"gin_tsv_bi": 50, "book_terms": 30, "tsv_bi_col": 50, "postings": 40, "pgts_index": 20}
    assert lib.keyword_disk_mb(sizes, "d1") == lib.keyword_disk_mb(sizes, "d2") == 130
    assert lib.keyword_disk_mb(sizes, "d3") == 170
    assert lib.keyword_disk_mb(sizes, "d4") == 70


def _cell(p50: float) -> dict:
    return {"p50_ms": p50, "calls": 100, "errors": 0}


def _step(speeds: dict[str, float], **extra: object) -> dict:
    """A step in which design d answers every case in speeds[d] ms."""
    cases = {c: {d: _cell(ms) for d, ms in speeds.items()} for c in ("A", "B", "C", "D")}
    return {"cases": cases, **extra}


def _results(small: dict, large: dict) -> dict:
    return {"steps": {"20000": small, "200000": large}}


GOOD = {
    "equiv": {"d2": {"queries": 50, "mismatches": 0}, "d3": {"queries": 50, "mismatches": 0}},
    "rate": {
        d: {"errors": 0, "cases": {c: {"p95_ms": 100.0} for c in ("A", "B", "C", "D")}}
        for d in lib.DESIGNS
    },
    "kw_disk_mb": {"d1": 100, "d2": 100, "d3": 150, "d4": 80},
    "add_book_s": {"d1": 1.0, "d2": 1.0, "d3": 1.5, "d4": 1.2},
    "overlap": {"d4": {"mean": 0.9}},
}


def test_fixed_query_wins_when_it_passes_everything() -> None:
    speeds = {"d1": 400.0, "d2": 10.0, "d3": 8.0, "d4": 6.0}
    res = _results(_step(speeds, **GOOD), _step(speeds, **GOOD))
    v = lib.evaluate(res, "20000", "200000")
    assert v["1"]["d2"]["pass"] is True
    assert v["2"]["d2"]["pass"] is True
    assert v["4"]["d2"]["pass"] is True
    assert v["6"]["d3"]["pass"] is True
    assert lib.winner(v, res, "200000").startswith("d2")


def test_word_list_wins_when_the_fixed_query_is_too_slow() -> None:
    speeds = {"d1": 400.0, "d2": 60.0, "d3": 8.0, "d4": 6.0}
    res = _results(_step(speeds, **GOOD), _step(speeds, **GOOD))
    v = lib.evaluate(res, "20000", "200000")
    assert v["1"]["d2"]["pass"] is False
    assert lib.winner(v, res, "200000").startswith("d3")


def test_growth_above_one_and_a_half_fails_criterion_2() -> None:
    small = _step({"d1": 400.0, "d2": 5.0, "d3": 5.0, "d4": 5.0}, **GOOD)
    large = _step({"d1": 400.0, "d2": 12.0, "d3": 5.0, "d4": 5.0}, **GOOD)
    v = lib.evaluate(_results(small, large), "20000", "200000")
    assert v["2"]["d2"]["pass"] is False
    assert v["2"]["d3"]["pass"] is True


def test_missing_numbers_are_undecided_not_failed() -> None:
    res = _results(_step({"d1": 400.0}), _step({"d1": 400.0}))
    v = lib.evaluate(res, "20000", "200000")
    assert v["1"]["d2"]["pass"] is None
    assert lib.winner(v, res, "200000").startswith("undecided")


def test_pg_textsearch_needs_its_open_criterion_before_it_can_win() -> None:
    speeds = {"d1": 400.0, "d2": 10.0, "d3": 8.0, "d4": 2.0}
    res = _results(_step(speeds, **GOOD), _step(speeds, **GOOD))
    v = lib.evaluate(res, "20000", "200000")
    assert v["5"]["d4"]["pass"] is None  # Hit@5 is measured elsewhere
    assert "unless d4" in lib.winner(v, res, "200000")


def test_the_rate_is_judged_per_case_and_the_big_book_has_no_limit() -> None:
    def rate(errors: int = 0, **p95: float) -> dict:
        cases = {c: {"p95_ms": v} for c, v in p95.items()}
        return {"rate": {"d2": {"errors": errors, "cases": cases}}}

    def verdict(step: dict) -> bool | None:
        return lib.evaluate(_results({}, step), "20000", "200000")["3"]["d2"]["pass"]

    assert verdict(rate(A=10, B=100, C=150, D=900)) is True
    assert verdict(rate(A=10, B=151, C=100, D=10)) is False
    assert verdict(rate(1, A=10, B=10, C=10, D=10)) is False
    assert verdict(rate(A=10, B=10)) is None
