"""Tests of the pure helpers of the Qdrant comparison (#491, experiments/qdrant-compare)."""

import ast
import asyncio
import copy
import importlib.util
import sys
import time
import tomllib
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[3]
SCALE = ROOT / "experiments" / "pgvector-scale"


def _load(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None
    assert spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


_load("bench_lib", SCALE / "bench_lib.py")  # compare_lib imports it by this name
lib = _load("compare_lib", ROOT / "experiments" / "qdrant-compare" / "compare_lib.py")


def _arm(p95: float = 50, recall: float = 1.0, held: float = 40, at_least: bool = False) -> dict:
    leg = {"errors": 0}
    case = {"total": {"p95_ms": p95}, "vec": leg, "kw": leg, "recall_mean": recall}
    return {
        "cases": {c: copy.deepcopy(case) for c in "ABC"},
        "rates": {c: {"held": held, "at_least": at_least} for c in "ABC"},
    }


def _copy(postgres: dict, qdrant: dict, in_step: bool | None = True) -> dict[str, Any]:
    return {
        "steps": {"200000": {"postgres": postgres, "qdrant": qdrant}},
        "consistency": {"in_step": in_step},
    }


def _outcome(*copies: dict) -> str:
    outcome: str = lib.judge_switch(list(copies), ["200000"])["200000"]["outcome"]
    return outcome


def test_equal_stores_leave_postgres_in_place() -> None:
    assert _outcome(*[_copy(_arm(), _arm())] * 2) == "postgres stays"


def test_a_faster_p95_under_the_limit_is_no_reason() -> None:
    assert _outcome(*[_copy(_arm(p95=250), _arm(p95=10))] * 2) == "postgres stays"


def test_a_missed_target_that_qdrant_meets_is_a_reason() -> None:
    assert _outcome(*[_copy(_arm(p95=400), _arm())] * 2) == "test the cheaper fix"


def test_a_need_in_different_cases_does_not_count() -> None:
    first, second = _arm(), _arm()
    first["cases"]["A"]["total"]["p95_ms"] = 400
    second["cases"]["B"]["total"]["p95_ms"] = 400
    assert _outcome(_copy(first, _arm()), _copy(second, _arm())) == "not decided"


@pytest.mark.parametrize(
    ("held", "expected"), [(120, "test the cheaper fix"), (113, "postgres stays")]
)
def test_capacity_needs_three_times(held: float, expected: str) -> None:
    assert _outcome(*[_copy(_arm(held=40), _arm(held=held))] * 2) == expected


def test_capacity_is_undecided_when_the_driver_limited_postgres() -> None:
    assert _outcome(*[_copy(_arm(at_least=True), _arm(held=320))] * 2) == "not decided"


def test_a_driver_limited_qdrant_rate_can_prove_enough_but_not_too_little() -> None:
    def outcome(held: float) -> str:
        return _outcome(*[_copy(_arm(held=40), _arm(held=held, at_least=True))] * 2)

    assert outcome(120) == "test the cheaper fix"
    assert outcome(80) == "not decided"


def test_capacity_is_judged_where_postgres_is_slowest() -> None:
    postgres = _arm(held=40)
    postgres["rates"]["C"]["held"] = 10
    assert lib.capacity({"postgres": postgres, "qdrant": _arm()})["case"] == "C"
    postgres["rates"]["A"]["held"] = 10  # a tie goes to the higher p95
    postgres["cases"]["A"]["total"]["p95_ms"] = 90
    assert lib.capacity({"postgres": postgres, "qdrant": _arm()})["case"] == "A"


@pytest.mark.parametrize(("in_step", "recall"), [(False, 1.0), (True, 0.94)])
def test_qdrant_must_qualify(in_step: bool, recall: float) -> None:
    copies = [_copy(_arm(p95=400), _arm(recall=recall), in_step)] * 2
    assert _outcome(*copies) == "postgres stays"


def test_copies_that_disagree_or_are_missing_decide_nothing() -> None:
    needed = _copy(_arm(p95=400), _arm())
    assert _outcome(needed, _copy(_arm(), _arm())) == "not decided"
    assert _outcome(needed) == "not decided"
    assert _outcome(needed, _copy(_arm(p95=400), _arm(), None)) == "not decided"
    assert _outcome(needed, {"steps": {}, "consistency": {"in_step": True}}) == "not decided"


def test_cpu_list() -> None:
    assert lib.cpu_list("0-1\n") == {0, 1}
    assert lib.cpu_list("0,2") == {0, 2}
    assert lib.cpu_list("0-1,4") == {0, 1, 4}


def test_stores_and_senders_never_share_a_core() -> None:
    neighbours = {0: "0-1", 1: "0-1", 2: "2-3", 3: "2-3"}
    assert lib.split_processors(neighbours) == ({0, 1}, {2, 3})
    apart = {0: "0,2", 1: "1,3", 2: "0,2", 3: "1,3"}
    assert lib.split_processors(apart) == ({0, 2}, {1, 3})
    single = {i: str(i) for i in range(4)}
    assert lib.split_processors(single) == ({0, 1}, {2, 3})
    # a processor this program may not use is left out
    assert lib.split_processors({0: "0,4", 1: "1,5"}) == ({0}, {1})
    with pytest.raises(ValueError, match="one physical core"):
        lib.split_processors({0: "0-1", 1: "0-1"})


def _row(qps: float, holds: bool, cpu: float = 0.5) -> dict:
    return {"qps": qps, "holds": holds, "driver_cpu": cpu}


def test_highest_rate() -> None:
    rows = [_row(10, True), _row(14, False)]
    assert lib.highest_rate(rows, True) == {"held": 10, "at_least": False}
    assert lib.highest_rate([_row(10, True), _row(14, False, 0.95)], True)["at_least"]
    assert lib.highest_rate([_row(10, True)], True) == {"held": 10, "at_least": True}
    assert lib.highest_rate([_row(10, False)], True)["held"] == 5
    assert lib.highest_rate([_row(10, False)], False)["held"] == 0


def test_rate_row_counts_cut_searches() -> None:
    assert lib.rate_row(10, 100, [50.0] * 100, [], 0, 0.3)["holds"]
    assert not lib.rate_row(10, 100, [50.0] * 94, [40.0] * 6, 0, 0.3)["holds"]  # too few done
    assert not lib.rate_row(10, 100, [50.0] * 95, [900.0] * 5, 0, 0.3)["holds"]  # p95
    assert not lib.rate_row(10, 100, [50.0] * 99, [], 1, 0.3)["holds"]  # an error


def test_open_loop_times_from_the_planned_start_and_cuts() -> None:
    async def call(i: int) -> bool:
        await asyncio.sleep(0 if i < 8 else 60)
        return i != 3

    done, cut, errors = asyncio.run(lib.open_loop(call, [i / 50 for i in range(10)], 0.4))
    assert (len(done), len(cut), errors) == (7, 2, 1)
    assert cut == pytest.approx([240, 220])


def test_open_loop_counts_searches_a_late_driver_never_started() -> None:
    async def call(i: int) -> bool:
        time.sleep(0.05)  # noqa: ASYNC251 - blocks the driver on purpose
        return True

    done, cut, errors = asyncio.run(lib.open_loop(call, [i / 1000 for i in range(100)], 0.2))
    assert len(done) + len(cut) + errors == 100
    assert len(cut) > 80


def test_choose_ef() -> None:
    good, bad = dict.fromkeys("ABC", 0.96), {"A": 1.0, "B": 1.0, "C": 0.9}
    assert lib.choose_ef({64: bad, 128: good}) == (128, True)
    assert lib.choose_ef({64: bad, 128: bad}) == (128, False)


def test_tuning_and_measured_queries_do_not_overlap() -> None:
    tuning, measured = lib.split_held({0: [1, 2, 3], 1: [4, 5, 6]}, 1)
    assert tuning == {0: [1], 1: [4]}
    assert measured == {0: [2, 3], 1: [5, 6]}


def test_search_paths_sums_segments() -> None:
    segment = {"filtered_plain": {"count": 2}, "unfiltered_hnsw": {"count": 1}}
    answer = {"result": {"collections": [{"segments": [segment, segment]}]}}
    assert lib.search_paths(answer) == {"filtered_plain": 4, "unfiltered_hnsw": 2}


def test_the_vector_index_is_the_one_of_the_scale_test() -> None:
    tree = ast.parse((SCALE / "bench.py").read_text(encoding="utf-8"))
    strings = {n.value for n in ast.walk(tree) if isinstance(n, ast.Constant)}
    assert lib.HNSW_SQL in strings


def test_the_kernel_carries_every_file_of_the_scale_test() -> None:
    folder = ROOT / "scripts" / "kaggle_kernels"
    scale, mine = (
        tomllib.loads((folder / f"{name}.toml").read_text(encoding="utf-8"))["files"]
        for name in ("pgvector_scale", "qdrant_compare")
    )
    assert scale.items() <= mine.items()
    assert all((ROOT / path).is_file() for path in mine)
    app = "apps/api/src/book_rag_api/"
    imported = {
        f"{app}{node.module.removeprefix('book_rag_api.')}.py"
        for path in mine
        if path.startswith(app)
        for node in ast.walk(ast.parse((ROOT / path).read_text(encoding="utf-8")))
        if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("book_rag_api.")
    }
    assert imported <= mine.keys()


def test_split_books_keeps_every_chunk() -> None:
    books = sys.modules["bench_lib"].layout(10, 3)
    cut, parent = lib.split_books(books, 2, 4)

    assert [b.index for b in cut] == list(range(len(cut)))
    assert [b.start for b in cut[1:]] == [b.end for b in cut[:-1]]
    assert cut[-1].end == books[-1].end
    assert cut[: len(books) - 2] == books[:-2]
    assert [parent[b.index] for b in cut if b.kind == "tiny"] == [books[-2].index] * 4 + [
        books[-1].index
    ] * 4
