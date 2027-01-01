"""The memory test of #670: its verdict rule, and both stages against small fake servers."""

import hashlib
import importlib.util
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[3]
for folder in ("experiments/shared", "experiments/serving"):
    sys.path.append(str(ROOT / folder))

import model_servers  # noqa: E402


def _load(name: str, path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # dataclasses look their module up
    spec.loader.exec_module(module)
    return module


run = _load("vllm_memory_run", ROOT / "experiments/vllm-memory/run.py")


def request(index: int, **changes: Any) -> dict[str, Any]:
    return {"index": index, "error": False, "cut_off": False, "prompt_tokens": 3000, **changes}


def vllm_facts(**changes: Any) -> dict[str, Any]:
    reading = {"running": 2.0, "paused": 0.0, "kv_use": 0.2}
    return {
        "start": "ok",
        "kind": "vllm",
        "level": 2,
        "context": 8192,
        "requests": [request(0), request(1)],
        "readings": [reading, {**reading, "running": 0.0}],
        "paused_before": 0.0,
        "log": {"engine_v1": True},
        **changes,
    }


def ollama_facts(log: dict[str, Any] | None = None, **changes: Any) -> dict[str, Any]:
    return {
        "start": "ok",
        "kind": "ollama",
        "level": 2,
        "context": 4096,
        "requests": [request(0), request(1)],
        "readings": [{"size": 100, "size_vram": 100}],
        "log": {
            "n_slots": 2,
            "n_ctx_slot": 4096,
            "layers_on_card": 29,
            "layers": 29,
            "peak_busy_slots": 2,
            "truncated_lines": [],
            **(log or {}),
        },
        **changes,
    }


def reading(**values: Any) -> dict[str, Any]:
    return {"running": 2.0, "paused": 0.0, "kv_use": 0.2, **values}


@pytest.mark.parametrize(
    ("facts", "others", "expected"),
    [
        (vllm_facts(), None, run.FITS),
        (ollama_facts(), {0: 3000, 1: 3000}, run.FITS),
        # paused
        (vllm_facts(readings=[reading(paused=1.0)]), None, run.NOT_FIT),
        # failed request
        (vllm_facts(requests=[request(0), request(1, error=True)]), None, run.NOT_FIT),
        # cut prompt: fewer tokens than elsewhere, or the log says so
        (ollama_facts(), {0: 3400}, run.NOT_FIT),
        (ollama_facts({"truncated_lines": ["truncating input prompt"]}), None, run.NOT_FIT),
        # partly off the card
        (ollama_facts(readings=[{"size": 100, "size_vram": 60}]), None, run.NOT_FIT),
        (ollama_facts({"layers_on_card": 20}), None, run.NOT_FIT),
        # never all in progress: memory free, memory full
        (vllm_facts(readings=[reading(running=1.0)]), None, run.NOT_MEASURED),
        (vllm_facts(readings=[reading(running=1.0, kv_use=0.95)]), None, run.NOT_FIT),
        (ollama_facts({"peak_busy_slots": 1}), None, run.NOT_MEASURED),
        # cut off, after all were in progress and before
        (vllm_facts(requests=[request(0, cut_off=True, error=True), request(1)]), None, run.FITS),
        (
            vllm_facts(
                requests=[request(0, cut_off=True, prompt_tokens=None), request(1)],
                readings=[reading(running=1.0)],
            ),
            None,
            run.NOT_MEASURED,
        ),
        # cut off before all were in progress: not measured, even with the memory nearly full
        (
            vllm_facts(
                requests=[request(0, cut_off=True, prompt_tokens=None), request(1)],
                readings=[reading(running=1.0, kv_use=0.95)],
            ),
            None,
            run.NOT_MEASURED,
        ),
        # readings that cannot be taken
        (vllm_facts(readings=[reading(running=None)]), None, run.NOT_MEASURED),
        (vllm_facts(readings=[reading(), reading(paused=None)]), None, run.NOT_MEASURED),
        (vllm_facts(readings=[reading(running=1.0, kv_use=None)]), None, run.NOT_MEASURED),
        (vllm_facts(readings=[]), None, run.NOT_MEASURED),
        (vllm_facts(paused_before=None), None, run.NOT_MEASURED),
        (vllm_facts(log={"engine_v1": None}), None, run.NOT_MEASURED),
        (vllm_facts(requests=[request(0), request(1, prompt_tokens=None)]), None, run.NOT_MEASURED),
        (ollama_facts(readings=[{"size": None, "size_vram": None}]), None, run.NOT_MEASURED),
        (ollama_facts({"layers": None, "layers_on_card": None}), None, run.NOT_MEASURED),
        (ollama_facts({"n_slots": None}), None, run.NOT_MEASURED),
        (ollama_facts({"peak_busy_slots": None}), None, run.NOT_MEASURED),
        (ollama_facts({"n_ctx_slot": 8192}), None, run.NOT_MEASURED),
        # the server did not start
        (vllm_facts(start="no_memory"), None, run.NOT_FIT),
        (vllm_facts(start="error"), None, run.ERROR),
    ],
)
def test_verdict(facts: dict, others: dict | None, expected: str) -> None:
    assert run.verdict(facts, others)[0] == expected


@pytest.mark.parametrize(
    ("limit", "tried", "reached"),
    [
        (96, [64, 96], "96 or more"),
        (64, [64, 96], "64"),
        (48, [64, 48], "48"),
        (32, [64, 48, 32], "32"),
        (0, [64, 48, 32, 16], "under 16"),
    ],
)
def test_the_run_starts_in_the_middle(limit: int, tried: list[int], reached: str) -> None:
    verdicts: dict[int, str] = {}
    while (level := run.next_level(verdicts)) is not None:
        verdicts[level] = run.FITS if level <= limit else run.NOT_FIT
    assert list(verdicts) == tried
    assert run.capacity(verdicts) == reached


def test_the_summary_prints_the_median_and_not_the_maximum() -> None:
    assert run.spread([4.0, 1.0, 2.0, 100.0], 0, 50, 100) == "1/3/100"
    assert run.spread([], 50) == "-"


def test_a_prompt_only_one_arm_counted_is_not_compared() -> None:
    one = {"level": 64, "requests": [request(0), request(1)]}
    two = {"level": 64, "requests": [request(0), request(1, prompt_tokens=None)]}
    assert "0/1, largest 3000" in run.prompt_check([one, two])


def test_the_backend_line_of_vllm_is_found(tmp_path: Path) -> None:
    log = tmp_path / "server.log"
    log.write_text("INFO [cuda.py:319] Using Triton backend on V1 engine.\n", encoding="utf-8")
    assert any("Using Triton backend on V1 engine." in x for x in run.evidence("vllm", log))


def test_capacity() -> None:
    fits, no = run.FITS, run.NOT_FIT
    assert run.capacity({16: fits, 32: fits, 48: no}) == "32"
    assert run.capacity({16: no}) == "under 16"
    assert run.capacity({16: fits, 32: run.NOT_MEASURED}) == "at least 16"
    assert run.capacity({16: run.ERROR}) == "not measured"
    assert run.capacity(dict.fromkeys(run.LEVELS["run"], fits)) == "96 or more"


def test_a_release_line_without_truncation_is_not_a_cut_prompt() -> None:
    """llama.cpp writes "truncated = 0" at every release (server-context.cpp, b11963)."""
    text = (
        "srv    load_model: initializing, n_slots = 2, n_ctx_slot = 4096, kv_unified = 'false'\n"
        "load_tensors: offloaded 29/29 layers to GPU\n"
        "slot launch_slot_: id  0 | task 0 | processing task, is_child = 0\n"
        "slot launch_slot_: id  1 | task 1 | processing task, is_child = 0\n"
        "slot      release: id  0 | task 0 | stop processing: n_tokens = 3200, truncated = 0\n"
        "slot launch_slot_: id  0 | task 2 | processing task, is_child = 0\n"
    )
    facts = run.log_facts("ollama", text)
    assert facts == {
        "n_slots": 2,
        "n_ctx_slot": 4096,
        "layers_on_card": 29,
        "layers": 29,
        "peak_busy_slots": 2,
        "truncated_lines": [],
    }
    cut = 'level=WARN msg="truncating input prompt" limit=4096\n... truncated = 1\n'
    assert len(run.log_facts("ollama", cut)["truncated_lines"]) == 2


def test_each_arm_sends_its_own_context_size() -> None:
    assert [run.sampling(a).get("num_ctx") for a in run.ARMS] == [None, 4096, 8192]
    assert run.sampling(run.ARMS[0])["ignore_eos"] is True


def test_the_prompts_differ_by_request_and_not_by_arm() -> None:
    prompt = {"messages": [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}]}
    first, second = run.messages_for(prompt, 16, 0), run.messages_for(prompt, 16, 1)
    assert first != second
    assert first[1]["content"].endswith(run.COPY_LINE)
    assert first == run.messages_for(prompt, 16, 0)


def test_the_shared_server_steps_match_the_serving_ones() -> None:
    import concurrency_bench

    assert model_servers.APP_SAMPLING == concurrency_bench.APP_SAMPLING
    messages = [{"role": "user", "content": "u"}]
    assert model_servers.with_nonce(messages, "n", 1, 2) == concurrency_bench.with_nonce(
        messages, "n", 1, 2
    )
    template = (ROOT / "experiments/serving/kaggle_fair_kernel.py.tmpl").read_text("utf-8")
    assert model_servers.OLLAMA_SHA256 in template
    assert f'VLLM_VERSION = "{model_servers.VLLM_VERSION}"' in template
    assert f'FLASHINFER_VERSION = "{model_servers.FLASHINFER_VERSION}"' in template
    env = model_servers.server_env({"A": "1"})
    assert env["CUDA_VISIBLE_DEVICES"] == "0"
    assert env["A"] == "1"


def test_a_metric_is_summed_and_a_missing_one_is_not_zero() -> None:
    text = '# TYPE x\nvllm:num_requests_running{a="1"} 2.0\nvllm:num_requests_running{a="2"} 3.0\n'
    assert run.metric(text, "vllm:num_requests_running") == 5
    assert run.metric(text, "vllm:num_preemptions_total") is None


class Fake:
    """Both servers as small local ones; the Ollama log is written as llama.cpp writes it."""

    interval_s = 0.02
    impossible_s = 5

    def __init__(self, hold_s: float = 0.2, cut_off_s: float = 20) -> None:
        self.hold_s, self.cut_off_s = hold_s, cut_off_s
        self.servers: dict[str, ThreadingHTTPServer] = {}
        self.bodies: list[tuple[str, int, dict]] = []

    def install(self, out: Path) -> dict[str, str]:
        return {"fake": "1"}

    def gpu_used(self) -> int:
        return 1000

    def start(self, arm: Any, level: int, log_path: Path, debug: bool) -> str:
        fake = self
        lines = ["Initializing a V1 LLM engine (v0.10.2)"]
        if arm.kind == "ollama":
            lines = [
                f"srv    load_model: initializing, n_slots = {level}, "
                f"n_ctx_slot = {arm.context}, kv_unified = 'false'",
                "load_tensors: offloaded 29/29 layers to GPU",
            ]
            lines += [
                f"slot launch_slot_: id {i} | task {i} | processing task" for i in range(level)
            ]
            lines += [
                f"slot      release: id {i} | task {i} | stop processing: truncated = 0"
                for i in range(level)
            ]
        log_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:
                pass

            def send(self, text: str) -> None:
                self.wfile.write(text.encode())
                self.wfile.flush()

            def do_GET(self) -> None:
                self.send_response(200)
                self.end_headers()
                if self.path == "/metrics":
                    self.send(
                        f"vllm:num_requests_running {level}\nvllm:num_requests_waiting 0\n"
                        "vllm:num_preemptions_total 0\nvllm:kv_cache_usage_perc 0.3\n"
                    )
                else:
                    off = 40 if level == 96 and arm.context == 8192 else 0
                    model = {
                        "size": 100 << 20,
                        "size_vram": (100 - off) << 20,
                        "context_length": arm.context,
                    }
                    self.send(json.dumps({"models": [model]}))

            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fake.bodies.append((arm.name, level, body))
                self.send_response(200)
                self.end_headers()
                hello = body["messages"][-1]["content"] == "Hello"
                if self.path == "/api/chat":
                    word = {"message": {"content": "a "}, "done": False}
                    end = {"done": True, "prompt_eval_count": 3000, "eval_count": 64}
                    self.send(json.dumps(word) + "\n")
                    time.sleep(0 if hello else fake.hold_s)
                    self.send(json.dumps(end) + "\n")
                else:
                    word = {"choices": [{"delta": {"content": "a "}}]}
                    usage = {"prompt_tokens": 3000, "completion_tokens": 64}
                    self.send(f"data: {json.dumps(word)}\n\n")
                    time.sleep(0 if hello else fake.hold_s)
                    self.send(f"data: {json.dumps({'choices': [], 'usage': usage})}\n\n")
                    self.send("data: [DONE]\n\n")

        class Server(ThreadingHTTPServer):
            request_queue_size = 128
            block_on_close = False

            def handle_error(self, *args: Any) -> None:
                pass  # a client that was cut off

        server = Server(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{server.server_address[1]}"
        self.servers[url] = server
        return url

    def stop(self, url: str) -> None:
        server = self.servers.pop(url)
        server.shutdown()
        server.server_close()


@pytest.fixture
def prompts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "prompts.jsonl"
    rows = [{"messages": [{"role": "user", "content": f"passages {i}"}]} for i in range(96)]
    path.write_bytes("".join(json.dumps(r) + "\n" for r in rows).encode())
    monkeypatch.setattr(run, "PROMPTS_SHA256", hashlib.sha256(path.read_bytes()).hexdigest())
    return path


def test_both_stages_against_fake_servers(
    tmp_path: Path, prompts: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out, fake = tmp_path / "out", Fake()
    args = ["--out", str(out), "--prompts", str(prompts)]
    run.main(["--stage", "check", *args], fake)
    summary = (out / "check" / "summary.txt").read_text(encoding="utf-8")
    for arm in ("V", "O4", "O8"):
        assert f"{arm} 16: fits" in summary
        assert f"{arm} 32: fits" in summary
    assert "0/48" in summary  # prompts counted differently
    assert "size_vram 62914560 of 104857600" in summary  # the impossible load is seen
    assert len(summary.splitlines()) < 50
    # every Ollama request, warm-up included, carries the arm's own context size
    for arm, level, body in fake.bodies:
        if arm != "V":
            expected = 4096 if arm == "O4" else 8192
            assert body["options"]["num_ctx"] == expected, (arm, level)
    run.main(["--stage", "run", *args], fake)
    assert json.loads((out / "run" / "capacity.json").read_text()) == {
        "V": "96 or more",
        "O4": "96 or more",
        "O8": "64",  # the fake puts part of the model off the card at 96 x 8192
    }
    assert len((out / "run" / "O4-96-requests.jsonl").read_text().splitlines()) == 96
    assert "===== COPY TO HERE =====" in capsys.readouterr().out
    assert not fake.servers


def test_a_level_past_its_time_is_cut_off_and_keeps_what_arrived(
    tmp_path: Path, prompts: Path
) -> None:
    fake = Fake(hold_s=1.5, cut_off_s=0.3)
    rows = run.read_prompts(prompts)
    facts = run.run_level(fake, run.ARMS[0], 4, 64, rows, tmp_path, False)
    assert facts["cut_off"]
    assert all(r["cut_off"] and r["t_first_token"] is not None for r in facts["requests"])
    assert run.verdict(facts)[0] == run.FITS  # all were in progress before the cut


def test_a_run_needs_a_finished_check_and_the_right_prompts(tmp_path: Path, prompts: Path) -> None:
    with pytest.raises(SystemExit, match="check stage"):
        run.main(
            ["--stage", "run", "--out", str(tmp_path / "o"), "--prompts", str(prompts)], Fake()
        )
    prompts.write_text("{}\n")
    with pytest.raises(SystemExit, match="sha256"):
        run.read_prompts(prompts)


def test_a_start_that_runs_out_of_memory_is_told_from_another_failure() -> None:
    assert run.start_failure("torch.OutOfMemoryError: CUDA out of memory")["start"] == "no_memory"
    assert run.start_failure("ValueError: unknown flag")["start"] == "error"
