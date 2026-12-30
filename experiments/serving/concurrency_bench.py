"""Concurrency benchmark of one OpenAI-compatible chat server (#245, pre-registered in
docs/benchmarks/vllm-concurrency-history.md).

Sends every prompt of a prompts file (`dump_prompts.py` output) to
`POST {BASE_URL}/v1/chat/completions` (API=openai, the default) or to Ollama's native
`POST {BASE_URL}/api/chat` (API=ollama) with `stream: true`, with C requests in flight at once
(a worker pool; each worker sends its next prompt when its previous one ends), for each C in
CONCURRENCY. The same script and the same prompts are used for every server. With the app's
settings (APP_SAMPLING) the request bodies are what the app's own adapters send (#339).

Per request: `t_first_token` (seconds from just before sending to the first non-empty content
delta), `t_total` (to the end of the stream), `output_tokens` (the server's count of them, else the
number of content deltas), `decode_tps` (output_tokens / (t_total - t_first_token)). Per level also
`wall_s` and `aggregate_tps` (all output tokens / wall time) and the peak GPU memory that
`nvidia-smi` reported while the level ran (whole GPU, so it includes any memory the server
reserves up front; vLLM reserves `gpu_memory_utilization` of the card for its KV cache).

Environment: BASE_URL, MODEL, LABEL, PROMPTS (required), CONCURRENCY ("1,4,16"), MAX_TOKENS
(256), OUT_DIR, GPU_INDEX (0), SERVER_INFO (free text stored in the summary), API ("openai" or
"ollama"), SAMPLING (a JSON object of sampling fields added to every request, for example the
penalty field a server needs to run without one), NONCE (unset: prompts are sent as they are; set:
every request gets its own first line at the start of its user message, so a server can reuse the
shared system prompt but not the passages of an earlier request; the same NONCE gives the same
lines, so two arms receive identical input, #339). Before each level C, C uncounted warm-up
requests are sent at once.

Each record also holds `index` (position in the prompts file) and, when the server reports them,
`prompt_tokens`, `cached_tokens` and `finish_reason`.
Standard library only, besides `measure.py` next to it (percentiles and bootstrap intervals).
"""

import hashlib
import json
import os
import subprocess
import sys
import threading
import time
import urllib.request
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from measure import bootstrap_ci, percentile

HERE = Path(__file__).resolve().parent

# What the app sends with every answer request, per API (`providers/ollama.py`, CHAT_OPTIONS, and
# `providers/openai_compat.py`); a test compares the request bodies with the adapters' own. The
# length cap (`num_predict`, `max_tokens`) is MAX_TOKENS, APP_MAX_TOKENS for the app's.
APP_MAX_TOKENS = 512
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


def parse_stream(
    lines: Iterable[tuple[float, bytes]], start: float, keep_text: bool = False
) -> dict[str, Any]:
    """Turn (timestamp, raw line) pairs of a chat-completions stream into one timing record.

    With `keep_text` the record also holds the answer text (the probe compares answers)."""
    rec: dict[str, Any] = {
        "t_first_token": None,
        "t_total": None,
        "output_tokens": 0,
        "error": False,
    }
    deltas = 0
    usage_tokens: int | None = None
    prompt_tokens: int | None = None
    cached_tokens: int | None = None
    finish_reason: str | None = None
    text: list[str] = []
    for ts, raw in lines:
        line = raw.decode("utf-8", errors="replace").strip()
        if not line.startswith("data:"):
            continue
        data = line[len("data:") :].strip()
        if data == "[DONE]":
            rec["t_total"] = ts - start
            break
        event = json.loads(data)
        usage = event.get("usage") or {}
        if usage.get("completion_tokens") is not None:
            usage_tokens = int(usage["completion_tokens"])
        if usage.get("prompt_tokens") is not None:
            prompt_tokens = int(usage["prompt_tokens"])
        details = usage.get("prompt_tokens_details") or {}
        if details.get("cached_tokens") is not None:
            cached_tokens = int(details["cached_tokens"])
        for choice in event.get("choices", []):
            finish_reason = choice.get("finish_reason") or finish_reason
            if (choice.get("delta") or {}).get("content"):
                deltas += 1
                text.append(choice["delta"]["content"])
                if rec["t_first_token"] is None:
                    rec["t_first_token"] = ts - start
    rec["output_tokens"] = usage_tokens if usage_tokens is not None else deltas
    rec["prompt_tokens"] = prompt_tokens
    rec["cached_tokens"] = cached_tokens
    rec["finish_reason"] = finish_reason
    if keep_text:
        rec["text"] = "".join(text)
    return _finish(rec)


def parse_ollama_stream(
    lines: Iterable[tuple[float, bytes]], start: float, keep_text: bool = False
) -> dict[str, Any]:
    """The same record from a native `/api/chat` stream (one JSON object per line)."""
    rec: dict[str, Any] = {
        "t_first_token": None,
        "t_total": None,
        "output_tokens": 0,
        "error": False,
    }
    text: list[str] = []
    last: dict[str, Any] = {}
    for ts, raw in lines:
        if not raw.strip():
            continue
        event = json.loads(raw)
        piece = (event.get("message") or {}).get("content")
        if piece:
            text.append(piece)
            if rec["t_first_token"] is None:
                rec["t_first_token"] = ts - start
        if event.get("done"):
            rec["t_total"] = ts - start
            last = event
            break
    rec["output_tokens"] = last.get("eval_count", len(text))
    rec["prompt_tokens"] = last.get("prompt_eval_count")
    rec["cached_tokens"] = last.get("prompt_eval_cached_count")
    rec["finish_reason"] = last.get("done_reason")
    if keep_text:
        rec["text"] = "".join(text)
    return _finish(rec)


def _finish(rec: dict[str, Any]) -> dict[str, Any]:
    """Mark a record with no token or no end as failed, else add its decode rate."""
    if rec["t_total"] is None or rec["t_first_token"] is None:
        rec["error"] = True
    elif rec["t_total"] > rec["t_first_token"] and rec["output_tokens"] > 1:
        rec["decode_tps"] = (rec["output_tokens"] - 1) / (rec["t_total"] - rec["t_first_token"])
    return rec


def request_body(
    api: str,
    model: str,
    messages: list[dict],
    max_tokens: int,
    sampling: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The body of one streamed request. `sampling` adds fields (and may override temperature 0):
    to the body itself for the OpenAI API, to `options` for Ollama's."""
    if api == "ollama":
        options = {"temperature": 0, **(sampling or {}), "num_predict": max_tokens}
        return {"model": model, "messages": messages, "stream": True, "options": options}
    return {
        "model": model,
        "messages": messages,
        "stream": True,
        "stream_options": {"include_usage": True},  # token counts, for the benchmark only
        "max_tokens": max_tokens,
        "temperature": 0,
        **(sampling or {}),
    }


def send(
    base_url: str,
    model: str,
    messages: list[dict],
    max_tokens: int,
    sampling: dict[str, Any] | None = None,
    keep_text: bool = False,
    api: str = "openai",
) -> dict[str, Any]:
    """One streamed request (`request_body`) and its timing record."""
    body = request_body(api, model, messages, max_tokens, sampling)
    parse = parse_ollama_stream if api == "ollama" else parse_stream
    req = urllib.request.Request(
        f"{base_url.rstrip('/')}{PATHS[api]}",
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    start = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=900) as resp:
            return parse(((time.perf_counter(), raw) for raw in resp), start, keep_text)
    except Exception as exc:
        return {
            "t_first_token": None,
            "t_total": None,
            "output_tokens": 0,
            "error": True,
            "error_message": f"{type(exc).__name__}: {exc}",
        }


def with_nonce(messages: list[dict], nonce: str, level: object, index: int) -> list[dict]:
    """A copy of `messages` whose last user message starts with a line unique to this request.

    The system message stays as it is, so a server may cache it as a shared prefix; the passages
    and question after the line cannot be reused from an earlier request. The line depends only on
    (nonce, level, index).
    """
    line = hashlib.sha256(f"{nonce}:{level}:{index}".encode()).hexdigest()[:16]
    at = max(i for i, m in enumerate(messages) if m["role"] == "user")
    changed = {**messages[at], "content": f"{line}\n{messages[at]['content']}"}
    return [*messages[:at], changed, *messages[at + 1 :]]


def stat(values: list[float]) -> dict[str, Any]:
    out: dict[str, Any] = {"n": len(values)}
    for name, p in (("p50", 50), ("p95", 95)):
        out[name] = percentile(values, p)
        out[f"{name}_ci95"] = bootstrap_ci(values, p, resamples=2_000)
    return out


def summarise_level(
    records: list[dict[str, Any]], wall_s: float, concurrency: int
) -> dict[str, Any]:
    ok = [r for r in records if not r["error"]]
    tokens = sum(r["output_tokens"] for r in ok)
    return {
        "concurrency": concurrency,
        "requests": len(records),
        "errors": len(records) - len(ok),
        "wall_s": wall_s,
        "output_tokens": tokens,
        "aggregate_tps": tokens / wall_s if wall_s else None,
        "t_first_token": stat([r["t_first_token"] for r in ok]),
        "t_total": stat([r["t_total"] for r in ok]),
        "decode_tps": stat([r["decode_tps"] for r in ok if "decode_tps" in r]),
    }


class VramWatcher:
    """Polls nvidia-smi for the used memory (MiB) of one GPU; `peak` after `stop()`."""

    def __init__(self, gpu_index: str, interval: float = 0.5) -> None:
        self.gpu_index, self.interval = gpu_index, interval
        self.peak: int | None = None
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _read(self) -> int | None:
        try:
            out = subprocess.run(
                [
                    "nvidia-smi",
                    "-i",
                    self.gpu_index,
                    "--query-gpu=memory.used",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True,
                text=True,
                timeout=10,
                check=True,
            ).stdout
            return int(out.strip().splitlines()[0])
        except Exception:
            return None

    def _run(self) -> None:
        while not self._stop.is_set():
            used = self._read()
            if used is not None and (self.peak is None or used > self.peak):
                self.peak = used
            self._stop.wait(self.interval)

    def start(self) -> "VramWatcher":
        self._thread.start()
        return self

    def stop(self) -> int | None:
        self._stop.set()
        self._thread.join()
        return self.peak


def warm_up(
    base_url: str,
    model: str,
    prompts: list[dict],
    concurrency: int,
    max_tokens: int,
    nonce: str = "",
    sampling: dict[str, Any] | None = None,
    api: str = "openai",
) -> None:
    """Send `concurrency` requests at once, uncounted, each with its own nonce line, so the server
    is at the width of the coming level (batch shapes, slots, kernels) before the clock starts."""

    def one(index: int) -> None:
        messages = prompts[index % len(prompts)]["messages"]
        if nonce:
            messages = with_nonce(messages, nonce, f"warm-{concurrency}", index)
        send(base_url, model, messages, max_tokens, sampling, api=api)

    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        list(pool.map(one, range(concurrency)))


def run_level(
    base_url: str,
    model: str,
    prompts: list[dict],
    concurrency: int,
    max_tokens: int,
    gpu_index: str,
    nonce: str = "",
    sampling: dict[str, Any] | None = None,
    api: str = "openai",
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    def one(item: tuple[int, dict]) -> dict[str, Any]:
        index, prompt = item
        messages = prompt["messages"]
        if nonce:
            messages = with_nonce(messages, nonce, concurrency, index)
        rec = send(base_url, model, messages, max_tokens, sampling, api=api)
        return {"index": index, **rec}

    watcher = VramWatcher(gpu_index).start()
    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        records = list(pool.map(one, enumerate(prompts)))
    wall = time.perf_counter() - t0
    peak = watcher.stop()
    summary = summarise_level(records, wall, concurrency)
    summary["peak_vram_mib"] = peak
    for key in ("prompt_tokens", "cached_tokens"):
        got = [r[key] for r in records if r.get(key) is not None]
        summary[key] = sum(got) if got else None
    return records, summary


def main() -> None:
    env = os.environ
    base_url, model, label = env["BASE_URL"], env["MODEL"], env.get("LABEL", "run")
    prompts = [
        json.loads(x)
        for x in Path(env["PROMPTS"]).read_text(encoding="utf-8").splitlines()
        if x.strip()
    ]
    levels = [int(x) for x in env.get("CONCURRENCY", "1,4,16").split(",")]
    max_tokens = int(env.get("MAX_TOKENS", "256"))
    sampling = json.loads(env.get("SAMPLING") or "{}")
    gpu_index, out_dir = env.get("GPU_INDEX", "0"), Path(env.get("OUT_DIR", HERE / "results"))
    nonce, api = env.get("NONCE", ""), env.get("API", "openai")
    summaries, raw = [], []
    for c in levels:
        warm_up(base_url, model, prompts, c, max_tokens, nonce, sampling, api)
        records, summary = run_level(
            base_url, model, prompts, c, max_tokens, gpu_index, nonce, sampling, api
        )
        summaries.append(summary)
        raw += [{"concurrency": c, **r} for r in records]
        print(
            json.dumps(
                {
                    k: summary[k]
                    for k in ("concurrency", "errors", "wall_s", "aggregate_tps", "peak_vram_mib")
                }
            ),
            flush=True,
        )
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{label}.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in raw), encoding="utf-8"
    )
    (out_dir / f"{label}-summary.json").write_text(
        json.dumps(
            {
                "label": label,
                "model": model,
                "server": env.get("SERVER_INFO", ""),
                "prompts": len(prompts),
                "max_tokens": max_tokens,
                "warmup": "C uncounted requests at once before each level",
                "api": api,
                "temperature": sampling.get("temperature", 0),
                "sampling": sampling,
                "nonce": nonce,
                "when": datetime.now(UTC).isoformat(timespec="seconds"),
                "levels": summaries,
            },
            indent=2,
        ),
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
