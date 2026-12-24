"""Tests of the pure helpers of the pgvector scale test (#418, experiments/pgvector-scale).

numpy is not a dependency of the repository, so the tests that need it skip without it; run them
with `uv run --with numpy pytest apps/api/tests/test_pgvector_bench_lib.py`.
"""

import importlib.util
import itertools
import re
import sys
import tomllib
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[3]


def _load() -> ModuleType:
    path = ROOT / "experiments" / "pgvector-scale" / "bench_lib.py"
    spec = importlib.util.spec_from_file_location("bench_lib", path)
    assert spec is not None
    assert spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod  # a dataclass looks its module up here
    spec.loader.exec_module(mod)
    return mod


lib = _load()


def test_overlong_words_are_dropped_and_the_rest_of_the_text_stays() -> None:
    short = "một câu bình thường"
    assert lib.drop_overlong_words(short) == short
    edge = "a" * lib.MAX_WORD_BYTES
    assert lib.drop_overlong_words(f"x {edge} y") == f"x {edge} y"
    assert lib.drop_overlong_words(f"x {edge}a y") == "x  y"
    # bytes count, not characters: 'ế' is three bytes
    assert lib.drop_overlong_words("x " + "ế" * 400 + " y") == "x  y"
    assert lib.drop_overlong_words("a\x00b") == "ab"
    # two of the longest words that stay make a pair the app's function accepts
    assert 2 * lib.MAX_WORD_BYTES + 1 <= 2046


@pytest.mark.parametrize(("n_small", "chunks"), [(75, 200_000), (375, 500_000), (875, 1_000_000)])
def test_layout_totals_at_the_three_steps(n_small: int, chunks: int) -> None:
    books = lib.layout(1000, n_small)
    assert books[-1].end == chunks
    assert [b.kind for b in books[:12]] == ["big"] + ["mid"] * 10 + ["small"]
    assert len(books) == 11 + n_small


def test_layout_books_are_contiguous_and_scale_down() -> None:
    books = lib.layout(10, 75)
    assert books[0].start == 0
    assert all(a.end == b.start for a, b in itertools.pairwise(books))
    assert books[0].size == 1000
    assert books[1].size == 25
    assert lib.rows_needed(books) == sum(b.size + b.held for b in books)
    assert books[-1].held == 20  # 20 held-back queries per normal book


def test_percentile_and_summarize() -> None:
    values = [float(v) for v in range(1, 101)]
    assert lib.percentile(values, 0.5) == 51.0
    assert lib.percentile(values, 0.99) == 100.0
    assert lib.percentile([7.0], 0.99) == 7.0
    assert lib.summarize([], 3) == {"calls": 0, "errors": 3}
    out = lib.summarize(values, 2)
    assert out["calls"] == 100
    assert out["errors"] == 2
    assert out["p95_ms"] == 96.0


def _cpuinfo(threads: list[tuple[int, int]], model: str = "Intel(R) Xeon(R) CPU @ 2.20GHz") -> str:
    return "\n".join(
        f"processor\t: {i}\nmodel name\t: {model}\n"
        f"physical id\t: {p}\ncore id\t\t: {c}\npower management:\n"
        for i, (p, c) in enumerate(threads)
    )


def test_cpu_info_counts_physical_cores_not_threads() -> None:
    assert lib.cpu_info(_cpuinfo([(0, 0), (0, 1), (0, 0), (0, 1)])) == {
        "cpu_model": "Intel(R) Xeon(R) CPU @ 2.20GHz",
        "physical_cores": 2,
    }


def test_cpu_info_counts_the_same_core_id_on_two_sockets_twice() -> None:
    assert lib.cpu_info(_cpuinfo([(0, 0), (1, 0)]))["physical_cores"] == 2


def test_cpu_info_is_none_where_a_field_is_missing() -> None:
    assert lib.cpu_info("") == {"cpu_model": None, "physical_cores": None}
    assert lib.cpu_info("processor : 0\nmodel name : X\n\nprocessor : 1\nmodel name : X\n") == {
        "cpu_model": "X",
        "physical_cores": None,
    }
    one_without_core_id = _cpuinfo([(0, 0)]) + "\nprocessor : 1\nphysical id : 0\n"
    assert lib.cpu_info(one_without_core_id)["physical_cores"] is None


def test_every_migration_is_in_the_kernel_bundle() -> None:
    files = tomllib.loads(
        (ROOT / "scripts" / "kaggle_kernels" / "pgvector_scale.toml").read_text(encoding="utf-8")
    )["files"]
    bundled = set(files)
    for migration in (ROOT / "apps" / "api" / "migrations" / "versions").glob("*.py"):
        assert migration.relative_to(ROOT).as_posix() in bundled
    for needed in (
        "apps/api/alembic.ini",
        "apps/api/migrations/env.py",
        "apps/api/migrations/script.py.mako",
        "experiments/pgvector-scale/bench.py",
        "experiments/pgvector-scale/bench_lib.py",
    ):
        assert needed in bundled
    assert all((ROOT / src).is_file() for src in bundled)


def test_the_benchmark_expects_the_versions_the_app_ships() -> None:
    bench = (ROOT / "experiments" / "pgvector-scale" / "bench.py").read_text(encoding="utf-8")
    dockerfile = (ROOT / "infra" / "db" / "Dockerfile").read_text(encoding="utf-8")
    match = re.search(r'APP_VERSIONS = \{"vector": "([^"]+)", "pg_textsearch": "([^"]+)"\}', bench)
    assert match is not None
    assert f"pgvector/pgvector:{match[1]}-pg17" in dockerfile
    assert f"postgresql-17-pg-textsearch={match[2]}" in dockerfile


def test_scans_between_keeps_only_the_paths_used() -> None:
    before = {"hnsw": 5, "book": 7, "seq_scan": 1}
    assert lib.scans_between(before, {"hnsw": 5, "book": 57, "seq_scan": 1, "new": 2}) == {
        "book": 50,
        "new": 2,
    }


def _unit_vectors(n: int, dim: int = 16, seed: int = 1):
    import numpy as np

    rng = np.random.default_rng(seed)
    v = rng.normal(size=(n, dim)).astype(np.float32)
    return v / np.linalg.norm(v, axis=1, keepdims=True)


def test_kth_scores_match_brute_force() -> None:
    np = pytest.importorskip("numpy")
    vectors = _unit_vectors(500)
    queries = _unit_vectors(7, seed=2)
    ranges = [(0, 120), (300, 500)]
    got = lib.kth_scores(vectors, ranges, queries, k=10, block=64)
    for q, g in zip(queries, got, strict=True):
        scores = np.concatenate([vectors[s:e] @ q for s, e in ranges])
        assert g == pytest.approx(np.sort(scores)[::-1][9], abs=1e-6)


def test_kth_scores_with_fewer_rows_than_k() -> None:
    np = pytest.importorskip("numpy")
    vectors = _unit_vectors(5)
    q = _unit_vectors(1, seed=3)
    got = lib.kth_scores(vectors, [(0, 5)], q, k=30)
    assert got[0] == pytest.approx(float((vectors @ q[0]).min()), abs=1e-6)
    assert np.isfinite(got).all()


def test_recall_one_perfect_partial_and_outside_ranges() -> None:
    np = pytest.importorskip("numpy")
    vectors = _unit_vectors(200)
    q = _unit_vectors(1, seed=4)[0]
    ranges = [(0, 100)]
    order = list(np.argsort(-(vectors[:100] @ q)))
    assert lib.recall_one(vectors, ranges, q, order[:30]) == 1.0
    assert lib.recall_one(vectors, ranges, q, order[:15]) == 0.5
    assert lib.recall_one(vectors, ranges, q, order[30:60]) == 0.0
    assert lib.recall_one(vectors, ranges, q, list(range(100, 130))) == 0.0  # outside the book
    assert lib.recall_one(vectors, ranges, q, []) == 0.0


def test_recall_one_counts_a_tie_with_the_kth_score_as_a_hit() -> None:
    np = pytest.importorskip("numpy")
    base = _unit_vectors(40)
    vectors = np.concatenate([base, base[29:30]])  # row 40 duplicates the 30th-best row
    q = base[0]
    top = list(np.argsort(-(vectors[:41] @ q)))
    kth_row = top[29]
    twin = 40 if kth_row == 29 else 29
    got = [i for i in top[:29]] + [twin if twin != kth_row else 40]
    assert lib.recall_one(vectors, [(0, 41)], q, got, k=30) >= 29 / 30


def test_recall_from_kth_agrees_with_recall_one() -> None:
    np = pytest.importorskip("numpy")
    vectors = _unit_vectors(300)
    q = _unit_vectors(1, seed=5)[0]
    returned = [int(i) for i in np.argsort(-(vectors @ q))[:20]]
    kth = lib.kth_scores(vectors, [(0, 300)], q[None, :])[0]
    assert lib.recall_from_kth(vectors, q, returned, float(kth)) == pytest.approx(
        lib.recall_one(vectors, [(0, 300)], q, returned)
    )


def test_p99_is_left_out_below_a_thousand_calls() -> None:
    assert lib.summarize([1.0] * 999, 0)["p99_ms"] is None
    assert lib.summarize([1.0] * 1000, 0)["p99_ms"] == 1.0


def test_percentile_interval_brackets_the_percentile_and_narrows_with_more_calls() -> None:
    values = [float(v) for v in range(300)]
    low, high = lib.percentile_interval(values, 0.95)
    assert (low, high) == (277.0, 293.0)  # rank 285 plus or minus 1.96 * sqrt(300 * .95 * .05)
    many = [v / 10 for v in range(3000)]
    low_many, high_many = lib.percentile_interval(many, 0.95)
    assert high_many - low_many < high - low
    assert lib.percentile_interval([7.0], 0.95) == (7.0, 7.0)


PLAN = """Limit  (cost=1.00..2.00 rows=30 width=24) (actual time=9.1..9.2 rows=30 loops=1)
  Buffers: shared hit=1200 read=34, temp read=5 written=6
  ->  Sort  (cost=1.00..2.00 rows=1000 width=24) (actual time=9.1..9.1 rows=30 loops=1)
        Buffers: shared hit=1100 read=30
Planning:
  Buffers: shared hit=77
Planning Time: 0.5 ms
Execution Time: 9.4 ms"""


def test_pages_of_counts_the_whole_search_and_not_the_planning() -> None:
    assert lib.pages_of(PLAN) == {"hit": 1200, "read": 34, "total": 1234}
    no_execution_pages = "Result  (actual rows=0)\nPlanning:\n  Buffers: shared hit=77"
    assert lib.pages_of(no_execution_pages)["total"] == 0


def _copy(recall: float = 0.99, p95: float = 100.0, errors: int = 0, cases: str = "ABC") -> dict:
    case = {
        "recall_mean": recall,
        "total": {"p95_ms": p95},
        "vec": {"errors": errors},
        "kw": {"errors": 0},
    }
    return {"steps": {"200000": {"cases": {c: case for c in cases}}}}


@pytest.mark.parametrize(
    ("second", "verdict"),
    [
        (_copy(recall=0.95, p95=300.0), "pass"),  # exactly on both limits
        (_copy(recall=0.9499), "borderline"),
        (_copy(p95=300.1), "borderline"),
        (_copy(errors=1), "borderline"),
        (_copy(cases="AB"), "not measured"),
        ({"steps": {}}, "not measured"),
    ],
)
def test_judge_needs_both_copies_to_pass(second: dict, verdict: str) -> None:
    assert lib.judge([_copy(), second], ["200000"])["200000"]["verdict"] == verdict


def test_judge_fails_a_size_that_misses_in_both_copies() -> None:
    out = lib.judge([_copy(p95=400.0), _copy(recall=0.5)], ["200000"])["200000"]
    assert out["verdict"] == "fail"
    assert out["misses"][0] == ["A: p95 400.0 ms", "B: p95 400.0 ms", "C: p95 400.0 ms"]
