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


def test_nonce_changes_only_the_start_of_the_first_message_and_is_reproducible() -> None:
    messages = [{"role": "system", "content": "S"}, {"role": "user", "content": "q"}]
    one = bench.with_nonce(messages, "n", 4, 0)
    assert one == bench.with_nonce(messages, "n", 4, 0)
    assert one != bench.with_nonce(messages, "n", 4, 1)
    assert one[0]["content"].endswith("\nS") and one[1] == messages[1]
    assert messages[0]["content"] == "S"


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


def test_verdict_needs_separated_rounds_and_a_gap() -> None:
    assert report.verdict([10, 11, 12], [20, 21, 22], True, "a", "b") == "b better"
    assert report.verdict([10, 11, 12], [20, 21, 22], False, "a", "b") == "a better"
    # separated, but under 20% of the larger median
    assert report.verdict([10, 10, 10], [11, 11, 11], True, "a", "b") == "no clear difference"
    # a large gap of medians, but the rounds overlap
    assert report.verdict([10, 10, 30], [20, 21, 22], True, "a", "b") == "no clear difference"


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


def test_invalid_reasons_flag_cache_hits_and_different_input() -> None:
    clean = {0: _record(5)}
    assert report.invalid_reasons(clean, clean, "a", "b") == []
    cached = report.invalid_reasons({0: _record(5, cached=50)}, clean, "a", "b")
    assert len(cached) == 1 and "cache" in cached[0]
    other = report.invalid_reasons(clean, {0: _record(5, prompt=101)}, "a", "b")
    assert len(other) == 1 and "same input" in other[0]


def test_report_survives_an_arm_whose_requests_all_failed(tmp_path: Path) -> None:
    for arm in ("a", "b"):
        for r in report.ROUNDS:
            failed = arm == "a"
            rows = [
                {
                    "concurrency": c,
                    "index": 0,
                    "error": failed,
                    "output_tokens": 0 if failed else 5,
                    "prompt_tokens": None if failed else 100,
                    "t_first_token": None if failed else 0.1,
                    "t_total": None if failed else 0.2,
                }
                for c in report.LEVELS
            ]
            levels = [
                {"concurrency": c, "aggregate_tps": 0.0, "output_tokens": 0, "peak_vram_mib": 1}
                for c in report.LEVELS
            ]
            text = "".join(json.dumps(x) + "\n" for x in rows)
            (tmp_path / f"{arm}-r{r}.jsonl").write_text(text, encoding="utf-8")
            summary = json.dumps({"levels": levels})
            (tmp_path / f"{arm}-r{r}-summary.json").write_text(summary, encoding="utf-8")
    lines = "\n".join(report.report_pair(tmp_path, "a", "b"))
    assert "INVALID" in lines and "failed requests" in lines and "better" not in lines
