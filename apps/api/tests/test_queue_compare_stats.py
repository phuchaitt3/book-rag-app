"""Tests of the pure helpers of the queue comparison (#419, experiments/queue-compare)."""

import importlib.util
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[3]


def _load() -> ModuleType:
    path = ROOT / "experiments" / "queue-compare" / "stats.py"
    spec = importlib.util.spec_from_file_location("queue_compare_stats", path)
    assert spec is not None
    assert spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


stats = _load()


def _row(event: str, job: int, t: float, book: str = "a", planned: float = 0.0) -> dict[str, Any]:
    return {"e": event, "job": job, "book": book, "planned": planned, "t": t}


def _starts(waits: list[float]) -> list[dict[str, Any]]:
    return [_row("start", i, i + w, planned=float(i)) for i, w in enumerate(waits)]


def test_a_step_with_short_waits_keeps_up() -> None:
    out = stats.step_result(_starts([0.1] * 10), planned=10, sent=10, last_planned=9.0)
    assert out["keeps_up"] is True
    assert out["lag_s"] == 0.1


@pytest.mark.parametrize(
    ("waits", "planned", "sent"),
    [
        ([0.1] * 9, 10, 10),  # one job never started
        ([0.1] * 10, 10, 9),  # one job was never confirmed as sent
        ([1.5] * 10, 10, 10),  # waits over 1 s
        ([0.1] * 99 + [5.5], 100, 100),  # p95 is fine, the last job is 5.5 s late
        ([], 10, 10),
    ],
)
def test_a_step_does_not_keep_up(waits: list[float], planned: int, sent: int) -> None:
    out = stats.step_result(_starts(waits), planned, sent, last_planned=float(planned - 1))
    assert out["keeps_up"] is False


def test_a_repeated_job_counts_once_by_its_first_start() -> None:
    rows = [_row("start", 0, 9.0), _row("start", 0, 0.2)]
    out = stats.step_result(rows, planned=1, sent=1, last_planned=0.0)
    assert (out["started"], out["wait_s"]["p50"]) == (1, 0.2)
    assert stats.runs_per_job(rows) == {0: 2}


def test_p99_needs_a_thousand_values() -> None:
    assert stats.summary([0.1] * 999)["p99"] is None
    assert stats.summary([0.1] * 1000)["p99"] == 0.1


def test_overlap_is_counted_per_book() -> None:
    rows = [
        _row("start", 0, 0.0, "a"),
        _row("start", 1, 0.5, "a"),
        _row("end", 0, 1.0, "a"),
        _row("end", 1, 1.5, "a"),
        _row("start", 2, 0.0, "b"),
        _row("end", 2, 1.0, "b"),
        _row("start", 3, 1.0, "b"),  # starts at the moment the other one ends
        _row("end", 3, 2.0, "b"),
    ]
    assert stats.overlapping_books(rows) == 1


def test_after_kill_separates_running_from_waiting_jobs() -> None:
    before = [_row("start", 0, 1.0), _row("end", 0, 2.0), _row("start", 1, 2.0)]
    after = [_row("start", 2, 12.0), _row("end", 2, 13.0), _row("start", 1, 40.0)]
    out = stats.after_kill(before, before + after, killed_at=10.0, total=4)
    assert (out["running_at_kill"], out["running_run_again"]) == (1, 1)
    assert out["run_again_after_s"]["p50"] == 30.0
    assert (out["waiting_at_kill"], out["waiting_started"]) == (2, 1)
    assert out["never_finished"] == 2  # job 1 started again but did not end, job 3 never ran


def _step(queue: str, rate: float, ok: bool = True, p95: float = 0.05, part: str = "ramp") -> Any:
    probe = {"search_s": {"p95": p95}}
    return {"part": part, "queue": queue, "rate": rate, "keeps_up": ok, "probe": probe}


def test_a_rate_counts_only_if_every_repeat_held_it() -> None:
    steps = [_step("postgres", 100)] * 3 + [_step("postgres", 200)] * 2
    steps.append(_step("postgres", 200, ok=False))
    assert stats.held_rate(steps, "postgres", 3) == 100
    assert stats.held_rate(steps, "redis", 3) == 0


@pytest.mark.parametrize(("p95", "ok"), [(0.059, True), (0.061, False)])
def test_small_search_times_get_ten_milliseconds(p95: float, ok: bool) -> None:
    steps = [_step("postgres", 100, p95=p95), _step("redis", 100, p95=0.049)]
    assert stats.limits(steps, 1)["limit_2_search"] is ok


def test_limits_fail_when_a_part_is_missing() -> None:
    out = stats.limits([_step("postgres", 100)], 1)
    assert out["limit_1_rate"] is True
    assert out["limit_2_search"] is False
    assert out["limit_3_history"] is False


@pytest.mark.parametrize(
    ("rate", "send_late", "search_late", "driver_cpu", "busy"),
    [
        (10, 0.99, 2.57, 0.42, True),  # the aborted run of 2026-12-24
        (100, 0.001, 0.2, 0.42, True),
        (100, 0.002, 0.002, 0.81, False),
        (1600, 0.78, 0.002, 1.98, False),  # the driver's own limit is a result
        (100, 2.44, 6.31, 1.80, True),  # no queue needs that much at 100 jobs per second
    ],
)
def test_lateness_without_driver_load_means_a_busy_machine(
    rate: float, send_late: float, search_late: float, driver_cpu: float, busy: bool
) -> None:
    step = {
        "rate": rate,
        "producer": {"send_late_s": {"p95": send_late}},
        "probe": {"late_s": {"p95": search_late}},
        "cpu": {"driver": driver_cpu},
    }
    assert stats.machine_busy(step) is busy
