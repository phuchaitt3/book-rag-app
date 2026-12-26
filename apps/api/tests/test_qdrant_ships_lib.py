"""Tests of the rule of the app's own Qdrant search (#561, experiments/qdrant-ships)."""

import copy
import importlib.util
import json
import re
import sys
import tomllib
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[3]
TESTS = ROOT / "experiments"


def _load(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None
    assert spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


# The judge puts the folders of the modules it needs on the path itself.
judge = _load("ships_judge", TESTS / "qdrant-ships" / "judge.py")
lib = sys.modules["ships_lib"]


def _step(recall: float = 0.98, p95: float = 100, errors: int = 0, same: bool = True) -> dict:
    ids = {"missing_in_qdrant": 0, "only_in_qdrant": 0, "equal": True}
    check = {"code": 0, "logged_s": 3.0, "wall_s": 4.0, "repaired": 0, "out_of_step": 0}
    check["own_mib"] = 120.0
    return {
        "cases": {
            c: {
                "recall_mean": recall,
                "total": {"p95_ms": p95},
                "vec": {"errors": errors},
                "kw": {"errors": 0},
            }
            for c in "ABC"
        },
        "rates": {c: {"held": 57, "at_least": False} for c in "ABC"},
        "ids": {
            **{m: ids for m in ("after_fill", "after_damage", "damaged")},
            "crashed": {**ids, "missing_in_qdrant": 500, "equal": False},
            "after_crash": {**ids, "equal": same},
        },
        "fill": check,
        "checks": {
            "quiet": [dict(check) for _ in range(5)],
            "under_load": {c: {**check, "after_s": 150.0} for c in "ABC"},
            "repair": {**check, "repaired": 3},
            "halves": {},
        },
        "crash": {"check": {**check, "repaired": 1}},
        "job_copy": {},
        "add_book": {},
    }


def _run(size: str, letter: str, **figures: float) -> dict:
    return {
        "finished": True,
        "total_s": 60,
        "machine": {"cpu_model": "Intel(R) Xeon(R) CPU @ 2.20GHz"},
        "args": {
            "small_size": 1000,
            "steps": judge.SIZES[size][1],
            "seed": judge.SEEDS[letter],
            "seconds": 300.0,
            "qps": 5,
            "rate_seconds": 30.0,
            "n_queries": 200,
        },
        "steps": {size: _step(**figures)},
    }


def test_two_runs_that_agree_settle_a_target_and_a_third_breaks_a_tie() -> None:
    good, slow = _step(), _step(p95=301)
    assert set(lib.judge_size([good, good]).values()) == {True}
    assert lib.judge_size([slow, slow])["B p95"] is False
    assert lib.judge_size([good, slow])["B p95"] is None
    assert lib.judge_size([good, slow])["B recall"] is True
    assert lib.judge_size([good, slow, good])["B p95"] is True
    assert lib.judge_size([good, slow, slow])["B p95"] is False


def test_the_limits_themselves_meet_the_targets() -> None:
    assert all(lib.targets(_step(recall=0.95, p95=300)).values())
    assert not lib.targets(_step(recall=0.9499))["A recall"]
    assert not lib.targets(_step(errors=1))["C errors"]


def test_a_difference_at_any_of_the_three_moments_misses_the_target() -> None:
    for moment in lib.COMPARED:
        step = _step()
        step["ids"] = copy.deepcopy(step["ids"])
        step["ids"][moment]["equal"] = False
        assert not lib.targets(step)["same chunks"]


def test_one_certain_miss_fails_whatever_a_third_run_would_say() -> None:
    assert lib.outcome({"1": {"x": True}, "2": {"x": True}}) == "pass"
    assert lib.outcome({"1": {"x": True}, "2": {"x": None}}) == "a third run decides"
    assert lib.outcome({"1": {"x": False}, "2": {"x": None}}) == "fail"


def test_the_interval_is_sixty_times_a_slow_check_in_whole_five_minutes() -> None:
    assert lib.interval_s([[1, 5.0, 9], [2, 2, 2]]) == 300
    assert lib.interval_s([[5.1] * 5, [2] * 5]) == 600
    assert lib.interval_s([[2] * 5, [10.0] * 5]) == 600
    assert lib.interval_s([[2] * 5, [10.1] * 5]) == 900


def test_a_check_above_162_mib_leaves_room_for_four_jobs() -> None:
    assert lib.jobs_per_worker(162) == 5
    assert lib.jobs_per_worker(162.1) == 4


def test_a_rate_has_dropped_only_if_every_run_is_more_than_two_steps_lower() -> None:
    assert lib.rate_dropped([20, 20], [57, 80])  # 57 -> 40 -> 28 -> 20
    assert not lib.rate_dropped([28, 20], [57, 80])
    assert not lib.rate_dropped([80, 113], [57, 57])


def test_the_result_line_is_the_one_that_the_check_logs() -> None:
    code = (ROOT / "apps/worker/src/book_rag_worker/vector_check.py").read_text(encoding="utf-8")
    template = re.search(r'"(vectors checked in [^"]*)"', code)
    assert template is not None
    line = template[1] % (1.25, 3, 0)
    assert lib.parse_check(f"INFO {line}\n") == {"logged_s": 1.2, "repaired": 3, "out_of_step": 0}
    with pytest.raises(ValueError, match="0 result lines"):
        lib.parse_check("Traceback")


def _write(folder: Path, runs: dict[tuple[str, str], dict]) -> None:
    for (size, letter), run in runs.items():
        name = f"results-full-{judge.SIZES[size][0]}-{letter}.json"
        (folder / name).write_text(json.dumps(run), encoding="utf-8")


def _result(folder: Path, capsys: pytest.CaptureFixture[str]) -> dict:
    judge.main(folder)
    out = capsys.readouterr().out
    return json.loads(out[out.index("\n{") :])


def test_the_judge_reads_the_files_and_uses_a_third_run(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    runs = {(size, x): _run(size, x) for size in judge.SIZES for x in "ab"}
    _write(tmp_path, runs)
    result = _result(tmp_path, capsys)
    assert result["outcome"] == "pass"
    assert result["check"]["interval_s"] == 300
    assert result["check"]["jobs_per_worker"] == 5

    _write(tmp_path, {("500000", "b"): _run("500000", "b", recall=0.9)})
    assert _result(tmp_path, capsys)["outcome"] == "a third run decides"
    _write(tmp_path, {("500000", "c"): _run("500000", "c")})
    assert _result(tmp_path, capsys)["outcome"] == "pass"
    _write(tmp_path, {("500000", "c"): _run("500000", "c", recall=0.9)})
    assert _result(tmp_path, capsys)["outcome"] == "fail"


def test_the_judge_refuses_a_run_that_does_not_count(tmp_path: Path) -> None:
    good = _run("200000", "a")
    assert judge.problems(good, "200000", "a") == []

    def changed(change) -> list[str]:
        run = copy.deepcopy(good)
        change(run, run["steps"]["200000"]["checks"]["under_load"]["B"])
        return judge.problems(run, "200000", "a")

    assert changed(lambda run, check: run.update(finished=False, stopped="5 hours"))
    assert changed(lambda run, check: check.update(code=1))
    assert changed(lambda run, check: check.update(repaired=1))
    assert changed(lambda run, check: check.update(after_s=300.4))
    assert changed(lambda run, check: run["args"].update(seconds=20))
    crashed = copy.deepcopy(good)
    crashed["steps"]["200000"]["ids"]["crashed"]["missing_in_qdrant"] = 0
    assert judge.problems(crashed, "200000", "a") == ["the crash left nothing to repair"]
    assert judge.problems(good, "200000", "b") == ["seed is 418, planned 419"]

    _write(tmp_path, {(size, x): _run(size, x) for size in judge.SIZES for x in "ab"})
    _write(tmp_path, {("1000000", "a"): {**_run("1000000", "a"), "finished": False}})
    with pytest.raises(SystemExit):
        judge.main(tmp_path)


def test_the_kernel_carries_every_module_that_its_test_files_import() -> None:
    kernel = ROOT / "scripts" / "kaggle_kernels" / "qdrant_ships.toml"
    files = tomllib.loads(kernel.read_text(encoding="utf-8"))["files"]
    folders = ("pgvector-scale", "qdrant-compare", "index-settings", "qdrant-ships")
    known = {p.stem for f in folders for p in (TESTS / f).glob("*.py")}
    top = {dest.removesuffix(".py"): src for src, dest in files.items() if "/" not in dest}
    for src in top.values():
        code = (ROOT / src).read_text(encoding="utf-8")
        used = set(re.findall(r"^\s*(?:from|import) (\w+)", code, flags=re.MULTILINE))
        assert used & known <= top.keys(), src
    # Everything else keeps its place, as the lockfile and `ships.py` need it.
    assert all(dest in (f"repo/{src}", Path(src).name) for src, dest in files.items())
    assert all((ROOT / src).exists() for src in files)
