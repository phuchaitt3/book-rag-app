import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

SERVING = Path(__file__).resolve().parents[3] / "experiments" / "serving"


def _load(name: str) -> ModuleType:
    sys.path.insert(0, str(SERVING))
    spec = importlib.util.spec_from_file_location(f"serving_{name}", SERVING / f"{name}.py")
    assert spec is not None
    assert spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


report = _load("fair_report")
bench = _load("concurrency_bench")


def test_nonce_starts_the_user_message_and_leaves_the_system_message_alone() -> None:
    messages = [{"role": "system", "content": "S"}, {"role": "user", "content": "q"}]
    one = bench.with_nonce(messages, "n", 4, 0)
    assert one == bench.with_nonce(messages, "n", 4, 0)
    assert one != bench.with_nonce(messages, "n", 4, 1)
    assert one[0] == messages[0]
    assert one[1]["content"].endswith("\nq") and len(one[1]["content"]) == 16 + 1 + 1
    assert messages[1]["content"] == "q"


def test_parse_stream_keeps_cached_tokens_and_finish_reason() -> None:
    usage = {
        "completion_tokens": 3,
        "prompt_tokens": 40,
        "prompt_tokens_details": {"cached_tokens": 32},
    }
    lines = [
        (1.0, b'data: {"choices": [{"delta": {"content": "a"}, "finish_reason": "length"}]}'),
        (2.0, f"data: {json.dumps({'choices': [], 'usage': usage})}".encode()),
        (2.1, b"data: [DONE]"),
    ]
    rec = bench.parse_stream(lines, 0.0)
    assert (rec["prompt_tokens"], rec["cached_tokens"], rec["finish_reason"]) == (40, 32, "length")
    assert "text" not in rec
    assert bench.parse_stream(lines, 0.0, keep_text=True)["text"] == "a"


def test_verdict_needs_apart_intervals_a_gap_and_a_gap_beyond_the_noise() -> None:
    low, high = (10.0, 9.0, 11.0), (20.0, 19.0, 21.0)
    assert report.verdict(low, high, True, "a", "b", 0.05) == "b better"
    assert report.verdict(low, high, False, "a", "b", 0.05) == "a better"
    # apart, but the gap is under 20% of the larger value
    assert report.verdict((10, 9.9, 10.1), (11, 10.9, 11.1), True, "a", "b", 0.0) == (
        "no clear difference"
    )
    # a large gap, but the intervals overlap
    assert report.verdict((10, 5, 30), (20, 19, 21), True, "a", "b", 0.0) == "no clear difference"
    # apart and a large gap, but the noise is as large as the gap
    assert "twice the noise" in report.verdict(low, high, True, "a", "b", 0.4)
    assert "no noise estimate" in report.verdict(low, high, True, "a", "b", None)


def _record(tokens: int, prompt: int = 100, cached: int | None = None) -> dict:
    return {
        "error": False,
        "output_tokens": tokens,
        "prompt_tokens": prompt,
        "cached_tokens": cached,
    }


def test_matched_keeps_prompts_with_similar_answer_lengths() -> None:
    a = {0: _record(100), 1: _record(10), 2: _record(50)}
    b = {0: _record(91), 1: _record(20), 2: {**_record(50), "error": True}}
    assert report.matched(a, b) == [0]


def test_invalid_reasons_allow_the_shared_prefix_but_not_more() -> None:
    limits = {"a": 216, "b": 216}
    clean = {0: _record(5)}
    assert report.invalid_reasons(clean, clean, "a", "b", limits) == []
    inside = {0: _record(5, cached=216)}
    assert report.invalid_reasons(inside, clean, "a", "b", limits) == []
    over = report.invalid_reasons({0: _record(5, cached=217)}, clean, "a", "b", limits)
    assert len(over) == 1 and "cached tokens" in over[0]
    other = report.invalid_reasons(clean, {0: _record(5, prompt=101)}, "a", "b", limits)
    assert len(other) == 1 and "same input" in other[0]


def _probe(
    folder: Path,
    arm: str,
    repeat_cached: int = 290,
    unique_cached: int = 200,
    same_text: bool = False,
) -> None:
    rows = [
        {"kind": "prefix", "prompt_tokens": 200, "cached_tokens": 0},
        {"kind": "repeat-1", "prompt_tokens": 300, "cached_tokens": 0},
        {"kind": "repeat-2", "prompt_tokens": 300, "cached_tokens": repeat_cached},
        {"kind": "unique-1", "prompt_tokens": 300, "cached_tokens": unique_cached},
        {"kind": "unique-2", "prompt_tokens": 300, "cached_tokens": unique_cached},
        {"kind": "penalty-1.0", "text": "same" if same_text else "one"},
        {"kind": "penalty-1.8", "text": "same" if same_text else "two"},
    ]
    (folder / f"{arm}-probe.json").write_text(json.dumps(rows), encoding="utf-8")


def test_probe_check_reads_the_limit_and_fails_each_control(tmp_path: Path) -> None:
    _probe(tmp_path, "good")
    assert report.probe_check(tmp_path, "good") == (216, [])
    _probe(tmp_path, "nocache", repeat_cached=0)
    assert "control failed" in report.probe_check(tmp_path, "nocache")[1][0]
    _probe(tmp_path, "leaky", unique_cached=250)
    assert "limit 216" in report.probe_check(tmp_path, "leaky")[1][0]
    _probe(tmp_path, "ignored", same_text=True)
    assert "not honoured" in report.probe_check(tmp_path, "ignored")[1][0]
    assert report.probe_check(tmp_path, "missing")[0] is None


def _write(
    folder: Path,
    arm: str,
    rnd: int,
    levels: tuple[int, ...],
    tps: float = 100.0,
    failed: bool = False,
) -> None:
    rows, summaries = [], []
    for c in levels:
        for i in range(60):
            wobble = 1 + (i % 5) / 100
            rows.append(
                {
                    "concurrency": c,
                    "index": i,
                    "error": failed,
                    "output_tokens": 0 if failed else 5,
                    "prompt_tokens": None if failed else 300,
                    "cached_tokens": None if failed else 200,
                    "t_first_token": None if failed else 0.1 * wobble,
                    "t_total": None if failed else 0.2 * wobble,
                    "decode_tps": 50.0 * wobble,
                }
            )
        summaries.append(
            {
                "concurrency": c,
                "aggregate_tps": tps,
                "output_tokens": 300,
                "peak_vram_mib": 1,
                "errors": 60 if failed else 0,
            }
        )
    text = "".join(json.dumps(x) + "\n" for x in rows)
    (folder / f"{arm}-r{rnd}.jsonl").write_text(text, encoding="utf-8")
    (folder / f"{arm}-r{rnd}-summary.json").write_text(
        json.dumps({"levels": summaries}), encoding="utf-8"
    )


def _folder(tmp_path: Path, a_tps: list[float], b_tps: list[float]) -> None:
    for arm, tps in (("vllm-awq", a_tps), ("ollama-q4km", b_tps)):
        _probe(tmp_path, arm)
        _write(tmp_path, arm, 1, report.LEVELS, tps[0])
        for rnd in (2, 3):
            _write(tmp_path, arm, rnd, (16,), tps[rnd - 1])


def test_decision_cell_reports_a_clear_win_when_the_noise_is_small(tmp_path: Path) -> None:
    _folder(tmp_path, [300, 304, 296], [100, 101, 99])
    pair, runs, noise = report.noise_estimate(tmp_path)
    assert pair == report.DECISION and runs == 3 and noise["aggregate"] < 0.05
    text = "\n".join(report.report_pair(tmp_path, *report.DECISION, noise))
    assert "DECISION: vllm-awq better" in text
    assert "INVALID" not in text


def test_decision_cell_says_no_difference_when_the_noise_is_as_large_as_the_gap(
    tmp_path: Path,
) -> None:
    _folder(tmp_path, [300, 200, 400], [100, 100, 100])
    _, _, noise = report.noise_estimate(tmp_path)
    text = "\n".join(report.report_pair(tmp_path, *report.DECISION, noise))
    assert "DECISION: no clear difference (gap within twice the noise)" in text


def test_a_pair_with_one_run_has_no_noise_estimate(tmp_path: Path) -> None:
    for arm in report.DECISION:
        _probe(tmp_path, arm)
        _write(tmp_path, arm, 1, report.LEVELS, 100.0)
    assert report.noise_estimate(tmp_path) == (None, 0, {})


def test_report_survives_an_arm_whose_requests_all_failed(tmp_path: Path) -> None:
    _probe(tmp_path, "a")
    _probe(tmp_path, "b")
    _write(tmp_path, "a", 1, report.LEVELS, failed=True)
    _write(tmp_path, "b", 1, report.LEVELS)
    lines = "\n".join(report.report_pair(tmp_path, "a", "b"))
    assert "INVALID" in lines and "failed requests" in lines and "better" not in lines


def test_report_says_so_when_an_arm_has_no_results(tmp_path: Path) -> None:
    _probe(tmp_path, "b")
    _write(tmp_path, "b", 1, report.LEVELS)
    lines = "\n".join(report.report_pair(tmp_path, "a", "b"))
    assert "not measured: no results for a" in lines
