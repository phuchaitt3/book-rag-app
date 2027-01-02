"""Model servers on a Kaggle GPU notebook: install vLLM and Ollama, start and stop one, ask it.

The steps were taken from experiments/serving/ (kaggle_fair_kernel.py.tmpl and
concurrency_bench.py), which stay as they are. Standard library only until something is installed.
Needs kaggle_steps.py beside it. Guide: experiments/shared/README.md.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import platform
import signal
import subprocess
import sys
import tarfile
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import kaggle_steps
import measuring

VLLM_VERSION = "0.10.2"
# Not the 0.3.0 of the vLLM extra, whose sampling kernel fails to launch on a T4 (#339).
FLASHINFER_VERSION = "0.5.3"
VLLM_VENV = Path("/tmp/v")
VLLM = str(VLLM_VENV / "bin" / "vllm")
OLLAMA_VERSION = "0.40.13"
# The checksum is the release asset's digest.
OLLAMA_URL = (
    f"https://github.com/ollama/ollama/releases/download/v{OLLAMA_VERSION}/"
    "ollama-linux-amd64.tar.zst"
)
OLLAMA_SHA256 = "c9490e0f520be21271d969e6703f012268b1d39f8b70dd58854e5bfef7a75bb6"
OLLAMA_DIR = Path("/tmp/ollama")
OLLAMA = str(OLLAMA_DIR / "bin" / "ollama")

# What the app sends with every answer request, per API; a test compares it with
# experiments/serving/concurrency_bench.py, which is compared with the app's adapters.
APP_SAMPLING: dict[str, dict[str, Any]] = {
    "ollama": {
        "temperature": 0.7,
        "top_p": 0.8,
        "top_k": 20,
        "repeat_penalty": 1.1,
        "num_ctx": 8192,
    },
    "openai": {"temperature": 0.7, "top_p": 0.8},
}
PATHS = {"openai": "/v1/chat/completions", "ollama": "/api/chat"}


def server_env(extra: Mapping[str, str] | None = None) -> dict[str, str]:
    """The environment of both servers: one card, and what vLLM needs on a T4 (#339)."""
    env = dict(os.environ)
    env["CUDA_VISIBLE_DEVICES"] = "0"  # the session has two cards
    # The V1 engine's Triton backend; the other backends failed on a T4.
    env["VLLM_ATTENTION_BACKEND"] = "TRITON_ATTN_VLLM_V1"
    # FlashInfer links its sampling kernel with -lcuda, which Kaggle keeps in the driver's folder.
    env["LIBRARY_PATH"] = ":".join(
        filter(None, ["/usr/local/nvidia/lib64", env.get("LIBRARY_PATH")])
    )
    return {**env, **(extra or {})}


def install_vllm() -> str:
    """vLLM in its own environment; returns the versions of vLLM, torch and FlashInfer."""
    kaggle_steps.sh(f"{sys.executable} -m pip install -q uv")
    # transformers 5 removed a tokenizer attribute that vLLM 0.10.2 reads at start-up.
    kaggle_steps.sh(
        f"uv venv --clear {VLLM_VENV} && uv pip install -q --python {VLLM_VENV}/bin/python "
        f"vllm=={VLLM_VERSION} flashinfer-python=={FLASHINFER_VERSION} "
        "'transformers>=4.55.2,<5'"
    )
    code = (
        "import vllm,torch,importlib.metadata as m;"
        "print(vllm.__version__,torch.__version__,m.version('flashinfer-python'))"
    )
    done = subprocess.run(
        [f"{VLLM_VENV}/bin/python", "-c", code], capture_output=True, text=True, env=server_env()
    )
    return done.stdout.strip()


def install_ollama() -> str:
    """A pinned Ollama release, unpacked only when its sha256 matches."""
    archive = Path("/tmp/ollama.tar.zst")
    urllib.request.urlretrieve(OLLAMA_URL, archive)
    digest = hashlib.sha256()
    with archive.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            digest.update(block)
    if digest.hexdigest() != OLLAMA_SHA256:
        raise SystemExit(f"the Ollama download does not match its checksum: {digest.hexdigest()}")
    kaggle_steps.sh(f"{sys.executable} -m pip install -q zstandard")
    import zstandard

    with (
        archive.open("rb") as fh,
        zstandard.ZstdDecompressor().stream_reader(fh) as raw,
        tarfile.open(fileobj=raw, mode="r|") as tar,
    ):
        tar.extractall(OLLAMA_DIR, filter="tar")
    done = subprocess.run([OLLAMA, "--version"], capture_output=True, text=True)
    return (done.stdout + done.stderr).strip()


def start(cmd: list[str], env: dict[str, str], log_path: Path) -> subprocess.Popen[bytes]:
    """Start a server in its own process group, with its whole output in `log_path`."""
    print("$", " ".join(cmd), flush=True)
    with log_path.open("wb") as log:
        return subprocess.Popen(
            cmd, env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True
        )


def get(url: str, timeout: float = 10) -> str:
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return resp.read().decode()


def wait_http(url: str, seconds: float, proc: subprocess.Popen[bytes]) -> bool:
    """Wait until `url` answers; False when the server ended or the time ran out."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if proc.poll() is not None:
            return False
        try:
            get(url)
            return True
        except Exception:
            time.sleep(2)
    return False


def gpu_used() -> int | None:
    """Memory in use on the first card, in MiB; None when it cannot be read."""
    cmd = ["nvidia-smi", "-i", "0", "--query-gpu=memory.used", "--format=csv,noheader,nounits"]
    try:
        done = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        return int(done.stdout.split()[0])
    except Exception:
        return None


def stop(
    proc: subprocess.Popen[bytes],
    used: Callable[[], int | None] = gpu_used,
    pause: float = 3,
) -> None:
    """Stop the server's process group and wait until the card is free again (under 300 MiB)."""

    def signal_group(sig: int) -> None:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, sig)  # started with its own session: the group id is the pid

    signal_group(signal.SIGTERM)
    held = None
    for i in range(60):
        time.sleep(pause)
        proc.poll()
        held = used()
        if proc.returncode is not None and held is not None and held < 300:
            return
        if i == 20:
            signal_group(getattr(signal, "SIGKILL", signal.SIGTERM))
    raise RuntimeError(f"the card still holds {held} MiB after stopping the server")


def with_nonce(messages: list[dict], nonce: str, level: object, index: int) -> list[dict]:
    """A copy of `messages` whose last user message starts with a line unique to this request.

    The line depends only on (nonce, level, index), so two servers receive the same text, and no
    server can reuse the passages of an earlier request from its cache.
    """
    line = hashlib.sha256(f"{nonce}:{level}:{index}".encode()).hexdigest()[:16]
    at = max(i for i, m in enumerate(messages) if m["role"] == "user")
    changed = {**messages[at], "content": f"{line}\n{messages[at]['content']}"}
    return [*messages[:at], changed, *messages[at + 1 :]]


def request_body(
    api: str, model: str, messages: list[dict], max_tokens: int, sampling: Mapping[str, Any]
) -> dict[str, Any]:
    """The body of one streamed request, on the OpenAI API or on Ollama's own."""
    if api == "ollama":
        options = {**sampling, "num_predict": max_tokens}
        return {"model": model, "messages": messages, "stream": True, "options": options}
    return {
        "model": model,
        "messages": messages,
        "stream": True,
        "stream_options": {"include_usage": True},
        "max_tokens": max_tokens,
        **sampling,
    }


def _read_line(api: str, raw: bytes, rec: dict[str, Any], now: float) -> bool:
    """Add one line of a stream to the record; True when the answer is complete."""
    line = raw.decode("utf-8", errors="replace").strip()
    if api == "openai":
        if not line.startswith("data:"):
            return False
        line = line.removeprefix("data:").strip()
        if line == "[DONE]":
            return True
    if not line:
        return False
    event = json.loads(line)
    if "error" in event:
        raise RuntimeError(str(event["error"]))
    if api == "openai":
        usage = event.get("usage") or {}
        if usage.get("prompt_tokens") is not None:
            rec["prompt_tokens"] = usage["prompt_tokens"]
        if usage.get("completion_tokens") is not None:
            rec["output_tokens"] = usage["completion_tokens"]
        cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens")
        if cached is not None:  # vLLM leaves it out when it is 0
            rec["cached_tokens"] = cached
        pieces = [(c.get("delta") or {}).get("content") for c in event.get("choices", [])]
        for choice in event.get("choices", []):
            rec["finish_reason"] = choice.get("finish_reason") or rec["finish_reason"]
    else:
        pieces = [(event.get("message") or {}).get("content")]
    for piece in pieces:
        if piece:
            rec["output_tokens"] += 1  # until the server's own count arrives
            if rec["t_first_token"] is None:
                rec["t_first_token"] = now
    if api == "ollama" and event.get("done"):
        rec["prompt_tokens"] = event.get("prompt_eval_count")
        rec["output_tokens"] = event.get("eval_count", rec["output_tokens"])
        rec["cached_tokens"] = event.get("prompt_eval_cached_count")
        rec["finish_reason"] = event.get("done_reason")
        return True
    return False


def new_record() -> dict[str, Any]:
    return {
        "error": False,
        "error_message": None,
        "t_first_token": None,
        "t_last": None,
        "t_total": None,
        "output_tokens": 0,
        "prompt_tokens": None,
        "cached_tokens": None,
        "finish_reason": None,
    }


def send(
    base_url: str,
    api: str,
    body: Mapping[str, Any],
    rec: dict[str, Any] | None = None,
    timeout: float = 900,
) -> dict[str, Any]:
    """One streamed request. `rec` (from `new_record`) is filled line by line as the answer
    arrives, so a request that is cut off keeps what it had."""
    rec = new_record() if rec is None else rec
    req = urllib.request.Request(
        f"{base_url.rstrip('/')}{PATHS[api]}",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    begun = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            for raw in resp:
                now = time.perf_counter() - begun
                done = _read_line(api, raw, rec, now)
                rec["t_last"] = now
                if done:
                    rec["t_total"] = now
                    break
        if rec["t_total"] is None or rec["t_first_token"] is None:
            rec["error"], rec["error_message"] = True, "the stream ended without a full answer"
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")[:500]
        rec["error"], rec["error_message"] = True, f"HTTP {exc.code}: {detail}"
    except Exception as exc:
        rec["error"], rec["error_message"] = True, f"{type(exc).__name__}: {exc}"[:500]
    return rec


def decode_tps(rec: Mapping[str, Any]) -> float | None:
    """Tokens a second after the first one, up to the last line that arrived."""
    first, last = rec.get("t_first_token"), rec.get("t_last")
    if first is None or last is None or last <= first or rec["output_tokens"] < 2:
        return None
    return (rec["output_tokens"] - 1) / (last - first)


class StartFailed(Exception):
    """A server did not come up; the message holds the end of its log."""


def launch(
    cmd: list[str], env: dict[str, str], ready_url: str, log_path: Path, seconds: float
) -> subprocess.Popen[bytes]:
    """Start a server and wait until `ready_url` answers; a server that does not is stopped."""
    proc = start(cmd, env, log_path)
    if not wait_http(ready_url, seconds, proc):
        stop(proc)
        raise StartFailed(log_path.read_text(errors="replace")[-4000:])
    return proc


def pull_ollama(url: str, model: str) -> str:
    """Download a model into a running Ollama server; returns the names and digests it holds."""
    subprocess.run([OLLAMA, "pull", model], env=server_env({"OLLAMA_HOST": url}), check=True)
    tags = json.loads(get(f"{url}/api/tags"))
    return " ".join(f"{m['name']} {m.get('digest', '')[:12]}" for m in tags.get("models", []))


def read_prompts(path: Path, sha256: str) -> list[dict]:
    """The rows of a prompts file; stops the run when it is not the file the plan names."""
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != sha256:
        raise SystemExit(f"{path.name} has sha256 {digest}, not {sha256}")
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def machine_facts(versions: Mapping[str, str], vllm_model: str) -> dict[str, Any]:
    """The hardware and versions of a session, with the revision of the downloaded vLLM weights."""
    query = ["nvidia-smi", "--query-gpu=name,driver_version,memory.total", "--format=csv,noheader"]
    try:
        cards = subprocess.run(query, capture_output=True, text=True, timeout=30).stdout.strip()
    except Exception as exc:
        cards = f"missing: {exc}"
    try:
        memory = Path("/proc/meminfo").read_text().splitlines()[0]
    except OSError:
        memory = "missing"
    folder = Path.home() / ".cache/huggingface/hub" / f"models--{vllm_model.replace('/', '--')}"
    revisions = " ".join(sorted(p.name for p in folder.glob("snapshots/*")))
    return {
        "machine": "Kaggle",
        "cards": cards.splitlines(),
        "card used": 0,
        "processor": measuring.cpu_info(),
        "memory": memory,
        "python": platform.python_version(),
        "versions": dict(versions),
        "vllm model": f"{vllm_model} {revisions or 'revision not found'}",
    }
