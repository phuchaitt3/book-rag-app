"""Tests of the pure helpers of the index-settings screening (#521, experiments/index-settings)."""

import importlib.util
import sys
import tomllib
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parents[3]


def _load(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None
    assert spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


lib = _load("screen_lib", ROOT / "experiments" / "index-settings" / "screen_lib.py")


def _size(index: dict[str, tuple[float, float]], exact: float = 100, inline: float = 40) -> dict:
    """`index`: per setting (recall, processor time), the same in B and C."""
    return {
        "index": {
            name: {c: {"recall_mean": recall, "postgres_ms": ms} for c in "BC"}
            for name, (recall, ms) in index.items()
        },
        "exact": {c: {"postgres_ms": exact} for c in "ABC"},
        "inline": {c: {"postgres_ms": inline} for c in "ABC"},
    }


def test_the_cheapest_setting_that_is_good_enough_at_every_size_is_chosen() -> None:
    small = _size({"low": (0.99, 5), "mid": (0.98, 20), "high": (0.99, 30)})
    large = _size({"low": (0.96, 5), "mid": (0.97, 25), "high": (0.99, 40)})
    assert lib.choose_index({200_000: small, 500_000: large}) == "mid"
    assert lib.choose_index({500_000: _size({"low": (0.96, 5)})}) is None


def test_the_index_is_forced_only_where_it_is_cheaper_at_every_size() -> None:
    sizes = {200_000: _size({"x": (0.99, 90)}), 500_000: _size({"x": (0.99, 60)})}
    assert lib.forced_cases(sizes, "x") == ["B", "C"]
    sizes[200_000]["exact"]["B"]["postgres_ms"] = 80
    assert lib.forced_cases(sizes, "x") == ["C"]


def test_inline_goes_on_at_half_the_cost_at_every_size() -> None:
    assert lib.inline_goes_on({1: _size({}, 100, 50), 2: _size({}, 100, 20)})
    assert not lib.inline_goes_on({1: _size({}, 100, 51), 2: _size({}, 100, 20)})


def test_the_setting_names_are_distinct_and_the_order_is_set_last() -> None:
    names = [lib.label(*s) for s in lib.index_settings()]
    assert len(set(names)) == 8
    assert lib.tune_sql(100, "relaxed_order")[-1].endswith("= relaxed_order")


def test_the_kernel_carries_the_files_of_the_scale_test_and_the_comparison() -> None:
    folder = ROOT / "scripts" / "kaggle_kernels"
    compare, mine = (
        tomllib.loads((folder / f"{name}.toml").read_text(encoding="utf-8"))["files"]
        for name in ("qdrant_compare", "index_settings")
    )
    assert {k: v for k, v in compare.items() if "qdrant_arm" not in k}.items() <= mine.items()
    assert all((ROOT / path).is_file() for path in mine)


def _run(rate: int, ms: float = 50, missed: str = "") -> dict:
    return {
        "rates": {c: {"held": rate, "at_least": False} for c in "ABC"},
        "cases": {c: {"total": {"p95_ms": 100}, "cpu": {"postgres_ms": ms}} for c in "ABC"},
        "missed": missed,
    }


def _judge(copies: dict[str, list[dict]], qdrant_rate: int = 20) -> dict:
    qdrant = {size: [_run(qdrant_rate)] * 2 for size in copies}
    return lib.judge(copies, qdrant, lambda x: [x["missed"]] if x["missed"] else [])


def test_the_cheaper_of_two_good_candidates_at_the_largest_size_ships() -> None:
    cheap, dear = _run(10, 40), _run(10, 60)
    out = _judge(
        {
            "200000": [{"index": cheap, "inline": dear}] * 2,
            "1000000": [{"index": dear, "inline": cheap}] * 2,
        }
    )
    assert out["ships"] == "inline"
    assert out["index"]["fixes_need"] is out["index"]["fixes_capacity"] is True


def test_a_miss_at_one_size_keeps_a_candidate_from_shipping() -> None:
    good, bad = _run(10), _run(10, missed="C: recall 0.9")
    out = _judge(
        {
            "200000": [{"index": good, "inline": good}] * 2,
            "500000": [{"index": bad, "inline": good}, {"index": good, "inline": bad}],
            "1000000": [{"index": good, "inline": bad}] * 2,
        }
    )
    assert out["index"]["need"] == {"200000": True, "500000": None, "1000000": True}
    assert out["index"]["fixes_need"] is None  # the copies disagree at one size
    assert out["inline"]["fixes_need"] is False
    assert out["ships"] is None


def test_capacity_needs_a_third_of_the_rate_of_qdrant() -> None:
    assert lib.capacity_fixed(_run(7), _run(20)) is True
    assert lib.capacity_fixed(_run(5), _run(20)) is False
    unbounded = _run(20)
    unbounded["rates"]["A"]["at_least"] = True
    assert lib.capacity_fixed(_run(7), unbounded) is None
