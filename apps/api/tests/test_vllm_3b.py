"""The 3B speed test of #677: its settings, speeds, validity checks and rounds, on fake servers."""

import hashlib
import importlib.util
import json
import sys
from collections.abc import Mapping
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.append(str(ROOT / "experiments/shared"))

import model_servers  # noqa: E402


def _load(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


run = _load("vllm_3b_run", ROOT / "experiments/vllm-3b/run.py")

LOGS = {
    "vllm": "Initializing a V1 LLM engine\nUsing Triton backend on V1 engine.\n"
    "Using FlashInfer for top-p & top-k sampling.\n",
    "ollama": "initializing, n_slots = 16, n_ctx_slot = 8192\noffloaded 37/37 layers to GPU\n"
    "release: stop processing: n_tokens = 33, truncated = 0\n",
}


class Fake:
    def __init__(self) -> None:
        self.started: list[str] = []
        self.bodies: list[tuple[str, dict[str, Any]]] = []
        self.cached = 200
        self.running = ""

    def install(self, out: Path) -> dict[str, str]:
        return {"ollama": "x"}

    def start(self, kind: str, log_path: Path) -> str:
        self.started.append(kind)
        self.running = kind
        log_path.write_text(LOGS[kind])
        return kind

    def stop(self, kind: str) -> None:
        self.running = ""

    def paused(self, url: str) -> float | None:
        return 0.0

    def gpu_used(self) -> int | None:
        return 1000

    def machine(self, versions: Mapping[str, str]) -> dict[str, Any]:
        return {"machine": "fake"}

    def send(self, url: str, api: str, body: Mapping[str, Any]) -> dict[str, Any]:
        self.bodies.append((self.running, dict(body)))
        rec = model_servers.new_record()
        rec.update(t_first_token=0.001, t_last=0.002, t_total=0.002, output_tokens=10)
        rec.update(prompt_tokens=3000, cached_tokens=self.cached, finish_reason="stop")
        return rec


@pytest.fixture
def prompts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "prompts.jsonl"
    rows = [
        {"messages": [{"role": "system", "content": "s"}, {"role": "user", "content": f"q{i}"}]}
        for i in range(208)
    ]
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    monkeypatch.setattr(run, "PROMPTS_SHA256", hashlib.sha256(path.read_bytes()).hexdigest())
    return path


def test_the_check_and_then_one_round_for_each_call(
    tmp_path: Path, prompts: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = Fake()
    monkeypatch.setattr(model_servers, "send", fake.send)
    out = tmp_path / "out"
    args = ["--out", str(out), "--prompts", str(prompts)]
    run.main(["--stage", "check", *args], host=fake)
    assert (out / "check/summary.txt").read_text().splitlines()[-1] == "VALID"
    sent: list[int] = []
    for number in (1, 2, 3):
        fake.bodies.clear()
        run.main(["--stage", "next", *args], host=fake)
        result = json.loads((out / f"round{number}/result.json").read_text())
        assert result["valid"], result["faults"]
        sent.append(len(fake.bodies))
    # Per server: round 1 is 1 + 64 and 16 + 208 requests, the later rounds 16 + 208.
    assert sent == [2 * (65 + 224), 2 * 224, 2 * 224]
    assert fake.started[-6:] == ["vllm", "ollama", "ollama", "vllm", "vllm", "ollama"]
    started = len(fake.started)
    run.main(["--stage", "next", *args], host=fake)
    assert len(fake.started) == started


def test_an_invalid_round_runs_again_and_is_kept(
    tmp_path: Path, prompts: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = Fake()
    monkeypatch.setattr(model_servers, "send", fake.send)
    out = tmp_path / "out"
    args = ["--out", str(out), "--prompts", str(prompts)]
    run.main(["--stage", "check", *args], host=fake)
    fake.cached = 220
    run.main(["--stage", "next", *args], host=fake)
    assert "NOT VALID" in (out / "round1/summary.txt").read_text()
    fake.cached = 219
    run.main(["--stage", "next", *args], host=fake)
    assert json.loads((out / "round1/result.json").read_text())["valid"]
    assert (out / "round1-old1/result.json").exists()


def test_both_servers_get_the_same_sampling_and_the_same_text(
    tmp_path: Path, prompts: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = Fake()
    monkeypatch.setattr(model_servers, "send", fake.send)
    run.main(["--stage", "check", "--out", str(tmp_path), "--prompts", str(prompts)], host=fake)
    vllm = [body for kind, body in fake.bodies if kind == "vllm"]
    ollama = [body for kind, body in fake.bodies if kind == "ollama"]
    assert [b["messages"] for b in vllm] != []
    assert sorted(str(b["messages"]) for b in vllm) == sorted(str(b["messages"]) for b in ollama)
    assert (vllm[0]["repetition_penalty"], vllm[0]["top_k"], vllm[0]["max_tokens"]) == (
        1.1,
        20,
        512,
    )
    options = ollama[0]["options"]
    assert (options["repeat_penalty"], options["top_k"], options["num_ctx"]) == (1.1, 20, 8192)
    assert options["num_predict"] == 512
    for key in ("temperature", "top_p"):
        assert vllm[0][key] == options[key]


def test_speeds_over_the_whole_run_and_the_busy_part() -> None:
    def record(sent: float, last: float, tokens: int) -> dict[str, Any]:
        rec = model_servers.new_record()
        rec.update(index=0, sent=sent, t_first_token=1.0, t_last=last, t_total=last)
        rec.update(output_tokens=tokens, finish_reason="length" if tokens == 512 else "stop")
        return rec

    # The last prompt goes out at 5 s; the long answer runs to 101 s.
    records = [record(0, 101, 512), record(0, 5, 40), record(5, 10, 90)]
    got = run.speeds(records, wall_s=101)
    assert got["requests_per_s"] == pytest.approx(3 / 101)
    assert got["tokens_per_s"] == pytest.approx(642 / 101)
    assert got["busy_s"] == 5
    assert got["busy_requests_per_s"] == pytest.approx(1 / 5)
    assert got["busy_tokens_per_s"] == pytest.approx((512 * 4 / 100 + 40) / 5)
    assert got["hit_limit"] == 1
    assert got["answer_tokens_median"] == 90


def test_what_makes_a_cell_invalid() -> None:
    def record(**changes: Any) -> dict[str, Any]:
        return {"index": 0, "error": False, "prompt_tokens": 3000, "cached_tokens": 200, **changes}

    good = {("vllm", 16): [record()], ("ollama", 16): [record()]}
    assert run.request_faults(good) == []
    # A server that leaves a zero out is fine while it reports others.
    none = {"vllm": [record(), record(index=1, cached_tokens=None)]}
    assert run.request_faults({("vllm", 16): none["vllm"], ("ollama", 16): none["vllm"]}) == []
    for bad, word in (
        (record(error=True, error_message="boom"), "failed"),
        (record(cached_tokens=None), "no cached token count"),
        (record(cached_tokens=220), "cached prompt tokens"),
        (record(prompt_tokens=2999), "counts differ"),
    ):
        faults = run.request_faults({**good, ("ollama", 16): [bad]})
        assert any(word in fault for fault in faults), faults


def test_the_logs_are_read() -> None:
    for kind, text in LOGS.items():
        assert run.log_faults(kind, text) == []
    assert len(run.log_faults("vllm", "nothing")) == 3
    assert len(run.log_faults("ollama", "nothing")) == 2
    cut = LOGS["ollama"].replace("16,", "8,") + "WARN truncating input prompt\n"
    assert len(run.log_faults("ollama", cut.replace("37/37", "30/37"))) == 3


def test_the_server_settings_are_the_plans() -> None:
    cmd, _, _ = run.command("vllm")
    assert "--enable-prompt-tokens-details" in cmd
    for flag, value in (
        ("--quantization", "awq"),
        ("--max-model-len", "8192"),
        ("--max-num-seqs", "16"),
        ("--gpu-memory-utilization", "0.85"),
    ):
        assert cmd[cmd.index(flag) + 1] == value
    _, env, _ = run.command("ollama")
    assert (env["OLLAMA_NUM_PARALLEL"], env["OLLAMA_CONTEXT_LENGTH"]) == ("16", "8192")
    assert run.PROMPTS_SHA256.startswith("fe229f2e")


def test_both_servers_report_their_cached_tokens() -> None:
    usage = {"prompt_tokens": 9, "prompt_tokens_details": {"cached_tokens": 4}}
    rec = model_servers.new_record()
    line = "data: " + json.dumps({"usage": usage, "choices": []})
    model_servers._read_line("openai", line.encode(), rec, 1.0)
    assert rec["cached_tokens"] == 4
    rec = model_servers.new_record()
    done = {"done": True, "prompt_eval_count": 9, "prompt_eval_cached_count": 3}
    model_servers._read_line("ollama", json.dumps(done).encode(), rec, 1.0)
    assert rec["cached_tokens"] == 3


def test_a_server_that_never_answers_is_stopped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log = tmp_path / "server.log"
    log.write_text("no memory")
    stopped: list[str] = []
    monkeypatch.setattr(model_servers, "start", lambda cmd, env, path: "proc")
    monkeypatch.setattr(model_servers, "wait_http", lambda url, seconds, proc: False)
    monkeypatch.setattr(model_servers, "stop", stopped.append)
    with pytest.raises(model_servers.StartFailed, match="no memory"):
        model_servers.launch([], {}, "url", log, 1)
    assert stopped == ["proc"]


def test_the_first_token_percentiles_are_not_the_slowest_request() -> None:
    def record(first: float) -> dict[str, Any]:
        rec = model_servers.new_record()
        rec.update(sent=0.0, t_first_token=first, t_last=first + 1, t_total=first + 1)
        rec.update(output_tokens=5, finish_reason="stop")
        return rec

    got = run.speeds([record(float(i)) for i in range(1, 101)], wall_s=101)
    assert (got["first_token_p50"], got["first_token_p95"]) == (51, 96)
