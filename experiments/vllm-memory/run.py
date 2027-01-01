"""How many requests at once fit on one T4: Ollama and vLLM (#670).

Plan: docs/benchmarks/vllm-memory.md. Design: README.md beside this file. The notebook runs
`--stage check` in its first cell and, after a person reviewed the summary, `--stage run` in the
second. Needs kaggle_steps.py, measuring.py, model_servers.py and prompts.jsonl beside it.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import re
import statistics
import subprocess
import sys
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.append(str(HERE.parent / "shared"))  # in the notebook the shared files are beside this one

import measuring  # noqa: E402
import model_servers  # noqa: E402

PROMPTS_SHA256 = "fe229f2ef7fe39a70e973dfd470c2620179f4b4e1106fa94394b909414a5c0f0"
COPY_LINE = "Ignore the question. Copy the passages above word for word, from the first one."
NONCE = "670"
VLLM_MODEL = "Qwen/Qwen2.5-3B-Instruct-AWQ"
OLLAMA_MODEL = "qwen2.5:3b-instruct"
LEVELS = {"check": (16, 32), "run": (16, 32, 48, 64, 96)}
MAX_TOKENS = {"check": 64, "run": 256}
START_LEVEL = 64  # the run begins here, then goes up if it fits and down if not
CUT_OFF_S = 600  # 300 in the plan; changed after the check, before the run (amendment 6)
START_S = 1200  # the first start of a server also downloads its model
IMPOSSIBLE_S = 180

FITS, NOT_FIT, NOT_MEASURED, ERROR = "fits", "does not fit", "not measured", "error"


@dataclass(frozen=True)
class Arm:
    name: str
    kind: str  # "vllm" or "ollama"
    context: int

    @property
    def api(self) -> str:
        return "openai" if self.kind == "vllm" else "ollama"

    @property
    def model(self) -> str:
        return "qwen" if self.kind == "vllm" else OLLAMA_MODEL


# The order matters: a lost session still leaves the pair that decides.
ARMS = (Arm("V", "vllm", 8192), Arm("O4", "ollama", 4096), Arm("O8", "ollama", 8192))


def sampling(arm: Arm) -> dict[str, Any]:
    """The app's settings; Ollama gets the arm's own context size, which would else be 8192."""
    fields = dict(model_servers.APP_SAMPLING[arm.api])
    if arm.kind == "ollama":
        fields["num_ctx"] = arm.context
    else:
        fields["ignore_eos"] = True
    return fields


def messages_for(prompt: Mapping[str, Any], level: int, index: int) -> list[dict]:
    messages = model_servers.with_nonce(prompt["messages"], NONCE, level, index)
    at = max(i for i, m in enumerate(messages) if m["role"] == "user")
    messages[at] = {**messages[at], "content": f"{messages[at]['content']}\n{COPY_LINE}"}
    return messages


# --- the server logs -----------------------------------------------------------------------

NO_MEMORY = re.compile(
    r"out of memory|outofmemoryerror|no available memory|insufficient memory|"
    r"(failed|unable) to allocate|cannot allocate|requires more system memory|"
    r"larger than the maximum number of tokens that can be stored",
    re.IGNORECASE,
)
SLOTS = re.compile(r"n_slots = (\d+), n_ctx_slot = (\d+)")
LAYERS = re.compile(r"offloaded\s+(\d+)/(\d+)\s+layers to GPU")
SLOT_EVENT = re.compile(r"id\s+(\d+) \| task -?\d+ \| (processing task|stop processing)")


def log_facts(kind: str, text: str) -> dict[str, Any]:
    """What the verdict reads from a server log; None where the log does not say."""
    if kind == "vllm":
        v1 = True if "V1 LLM engine" in text else False if "V0 LLM engine" in text else None
        return {"engine_v1": v1}
    slots = SLOTS.findall(text)
    layers = LAYERS.findall(text)
    busy: set[str] = set()
    peak: int | None = None
    for slot, event in SLOT_EVENT.findall(text):
        if event == "processing task":
            busy.add(slot)
            peak = max(peak or 0, len(busy))
        else:
            busy.discard(slot)
    # Every release line says "truncated = 0" when nothing was cut.
    cut = [
        line[:300]
        for line in text.splitlines()
        if "truncat" in line.lower() and not re.search(r"truncated = 0\b", line)
    ]
    return {
        "n_slots": int(slots[-1][0]) if slots else None,
        "n_ctx_slot": int(slots[-1][1]) if slots else None,
        "layers_on_card": int(layers[-1][0]) if layers else None,
        "layers": int(layers[-1][1]) if layers else None,
        "peak_busy_slots": peak,
        "truncated_lines": cut[:5],
    }


# --- the verdict ---------------------------------------------------------------------------


def verdict(
    facts: Mapping[str, Any], others: Mapping[int, int] | None = None
) -> tuple[str, list[str]]:
    """Whether a level fits, from its facts alone, and why not.

    `others`: prompt position -> the largest prompt token count the other servers reported for it.
    A sign that it does not fit wins over a check that cannot be read; a check that cannot be
    read never gives "fits".
    """
    if facts["start"] == "no_memory":
        return NOT_FIT, ["the server did not start for lack of memory"]
    if facts["start"] != "ok":
        return ERROR, [f"the server did not start: {facts.get('start_message')}"]
    level, kind = facts["level"], facts["kind"]
    requests, readings, log = facts["requests"], facts["readings"], facts["log"]
    no_fit: list[str] = []
    unknown: list[str] = []

    failed = [r for r in requests if r["error"] and not r["cut_off"]]
    if failed:
        no_fit.append(f"{len(failed)} requests failed")
    if len(requests) != level:
        unknown.append(f"{len(requests)} of {level} requests recorded")
    if any(r["prompt_tokens"] is None for r in requests if not r["error"] and not r["cut_off"]):
        unknown.append("a prompt token count is missing")
    short = [
        r
        for r in requests
        if r["prompt_tokens"] is not None and r["prompt_tokens"] < (others or {}).get(r["index"], 0)
    ]
    if short:
        no_fit.append(f"{len(short)} prompts have fewer tokens than on another server")

    def seen(key: str) -> list[Any]:
        return [x[key] for x in readings if x.get(key) is not None]

    if kind == "vllm":
        if log["engine_v1"] is not True:
            unknown.append("the log does not show the V1 engine")
        before = facts["paused_before"]
        after = readings[-1].get("paused") if readings else None
        paused = max(seen("paused"), default=None)
        if before is None or after is None or paused is None:
            unknown.append("the paused counter cannot be read")
        if before is not None and paused is not None and paused > before:
            no_fit.append("requests were paused")
        running = max(seen("running"), default=None)
        if running is None:
            unknown.append("the number in progress cannot be read")
        elif running < level:
            used = max(seen("kv_use"), default=None)
            if any(r["cut_off"] for r in requests):
                unknown.append(f"cut off with at most {running:.0f} in progress")
            elif used is not None and used >= 0.9:
                no_fit.append(f"at most {running:.0f} in progress, memory {used:.0%} full")
            else:
                unknown.append(f"at most {running:.0f} in progress, memory did not decide")
    else:
        if log["truncated_lines"]:
            no_fit.append("the log says a prompt was truncated")
        pairs = [
            (x["size"], x["size_vram"])
            for x in readings
            if x.get("size") and x.get("size_vram") is not None
        ]
        if not pairs:
            unknown.append("the model's place on the card cannot be read")
        elif any(vram < size for size, vram in pairs):
            no_fit.append("part of the model is off the card")
        if log["layers"] is None:
            unknown.append("the log does not say how many layers are on the card")
        elif log["layers_on_card"] < log["layers"]:
            no_fit.append(f"{log['layers_on_card']} of {log['layers']} layers on the card")
        if log["n_ctx_slot"] != facts["context"]:
            unknown.append(f"context per slot is {log['n_ctx_slot']}, not {facts['context']}")
        if log["n_slots"] != level:
            unknown.append(f"the log shows {log['n_slots']} slots, not {level}")
        if log["peak_busy_slots"] is None:
            unknown.append("the log has no slot start lines")
        elif log["peak_busy_slots"] < level:
            unknown.append(f"at most {log['peak_busy_slots']} slots working at once")

    if no_fit:
        return NOT_FIT, no_fit + unknown
    if unknown:
        return NOT_MEASURED, unknown
    return FITS, []


def next_level(verdicts: Mapping[int, str]) -> int | None:
    """The level an arm of the run tries next, or None when its capacity is settled."""
    levels = LEVELS["run"]
    if START_LEVEL not in verdicts:
        return START_LEVEL
    start = levels.index(START_LEVEL)
    if verdicts[START_LEVEL] == FITS:  # up, until one does not fit
        for level in levels[start + 1 :]:
            if level not in verdicts:
                return level
            if verdicts[level] != FITS:
                return None
    else:  # down, until one fits
        for level in reversed(levels[:start]):
            if level not in verdicts:
                return level
            if verdicts[level] == FITS:
                return None
    return None


def capacity(verdicts: Mapping[int, str]) -> str:
    """The highest level that fits, from the levels of one arm in the run."""
    levels = LEVELS["run"]
    fitting = [level for level in levels if verdicts.get(level) == FITS]
    if not fitting:
        return f"under {levels[0]}" if verdicts.get(levels[0]) == NOT_FIT else "not measured"
    best = fitting[-1]
    if best == levels[-1]:
        return f"{best} or more"
    above = verdicts.get(levels[levels.index(best) + 1])
    return str(best) if above == NOT_FIT else f"at least {best}"


def usable(requests: list[dict[str, Any]]) -> tuple[bool, float, float]:
    """MLPerf's chat limits: 2 s to the first token and 5 tokens/s, each met by 99% of requests."""
    n = len(requests) or 1
    first = sum(r["t_first_token"] is not None and r["t_first_token"] <= 2 for r in requests) / n
    speed = sum((model_servers.decode_tps(r) or 0) >= 5 for r in requests) / n
    return first >= 0.99 and speed >= 0.99, first, speed


# --- one level -----------------------------------------------------------------------------


class StartFailed(Exception):
    """A server did not come up; the message holds the end of its log."""


class Kaggle:
    """The real servers. A test replaces this with small fake ones."""

    cut_off_s: float = CUT_OFF_S
    impossible_s: float = IMPOSSIBLE_S
    interval_s: float = 1

    def __init__(self) -> None:
        self.procs: dict[str, subprocess.Popen[bytes]] = {}

    def install(self, out: Path) -> dict[str, str]:
        versions = {
            "vllm, torch, flashinfer": model_servers.install_vllm(),
            "ollama": model_servers.install_ollama(),
        }
        url = self.start(ARMS[1], 1, out / "pull-server.log", debug=False)
        try:
            subprocess.run(
                [model_servers.OLLAMA, "pull", OLLAMA_MODEL],
                env=model_servers.server_env({"OLLAMA_HOST": url}),
                check=True,
            )
            tags = json.loads(model_servers.get(f"{url}/api/tags"))
            versions["ollama model"] = " ".join(
                f"{m['name']} {m.get('digest', '')[:12]}" for m in tags.get("models", [])
            )
        finally:
            self.stop(url)
        return versions

    def start(self, arm: Arm, level: int, log_path: Path, debug: bool) -> str:
        if arm.kind == "vllm":
            url, ready = "http://127.0.0.1:8000", "/v1/models"
            cmd = [model_servers.VLLM, "serve", VLLM_MODEL]
            cmd += ["--quantization", "awq", "--dtype", "half", "--max-model-len", "8192"]
            cmd += ["--gpu-memory-utilization", "0.85", "--max-num-seqs", str(level)]
            cmd += ["--max-num-batched-tokens", "2048", "--port", "8000"]
            cmd += ["--served-model-name", arm.model]
            env = model_servers.server_env()
        else:
            url, ready = "http://127.0.0.1:11434", "/api/tags"
            cmd = [model_servers.OLLAMA, "serve"]
            settings = {
                "OLLAMA_HOST": "127.0.0.1:11434",
                "OLLAMA_NUM_PARALLEL": str(level),
                "OLLAMA_CONTEXT_LENGTH": str(arm.context),
                "OLLAMA_KEEP_ALIVE": "60m",
            }
            if debug:
                settings["OLLAMA_DEBUG"] = "1"
            env = model_servers.server_env(settings)
        proc = model_servers.start(cmd, env, log_path)
        if not model_servers.wait_http(url + ready, START_S, proc):
            self.procs[url] = proc
            self.stop(url)
            raise StartFailed(log_path.read_text(errors="replace")[-4000:])
        self.procs[url] = proc
        return url

    def stop(self, url: str) -> None:
        model_servers.stop(self.procs.pop(url))

    def gpu_used(self) -> int | None:
        return model_servers.gpu_used()


def metric(text: str, *names: str) -> float | None:
    """The sum of a Prometheus metric over its labels, under the first of `names` that exists."""
    for name in names:
        found = re.findall(rf"^{re.escape(name)}(?:\{{[^}}]*\}})?\s+(\S+)", text, re.MULTILINE)
        if found:
            return sum(float(v) for v in found)
    return None


def read_server(host: Any, arm: Arm, url: str, seconds: float) -> dict[str, Any]:
    """One reading. What cannot be read is None, never 0."""
    row: dict[str, Any] = {"t": round(seconds, 1), "card_mib": host.gpu_used()}
    try:
        if arm.kind == "vllm":
            text = model_servers.get(f"{url}/metrics", timeout=5)
            row["running"] = metric(text, "vllm:num_requests_running")
            row["waiting"] = metric(text, "vllm:num_requests_waiting")
            row["paused"] = metric(text, "vllm:num_preemptions_total", "vllm:num_preemptions")
            row["kv_use"] = metric(text, "vllm:kv_cache_usage_perc", "vllm:gpu_cache_usage_perc")
        else:
            models = json.loads(model_servers.get(f"{url}/api/ps", timeout=5)).get("models") or []
            loaded = models[0] if models else {}
            row["size"] = loaded.get("size")
            row["size_vram"] = loaded.get("size_vram")
            row["context"] = loaded.get("context_length")
    except Exception as exc:
        row["missing"] = f"{type(exc).__name__}: {exc}"[:200]
    return row


def start_failure(message: str) -> dict[str, Any]:
    return {
        "start": "no_memory" if NO_MEMORY.search(message) else "error",
        "start_message": message[-600:],
    }


def warm_up(arm: Arm, url: str, timeout: float) -> dict[str, Any]:
    hello = [{"role": "user", "content": "Hello"}]
    body = model_servers.request_body(arm.api, arm.model, hello, 4, sampling(arm))
    return model_servers.send(url, arm.api, body, timeout=timeout)


def run_level(
    host: Any,
    arm: Arm,
    level: int,
    max_tokens: int,
    prompts: list[dict],
    out: Path,
    debug: bool,
) -> dict[str, Any]:
    """Send `level` prompts at once, read the server every second, and keep everything."""
    base = out / f"{arm.name}-{level}"
    log_path = Path(f"{base}-server.log")
    facts: dict[str, Any] = {
        "arm": arm.name,
        "kind": arm.kind,
        "context": arm.context,
        "level": level,
        "max_tokens": max_tokens,
        "start": "ok",
        "cut_off": False,
        "requests": [],
        "readings": [],
    }
    print(f"=== {arm.name} at {level}", flush=True)
    began = time.monotonic()
    try:
        url = host.start(arm, level, log_path, debug)
    except StartFailed as exc:
        return {**facts, **start_failure(str(exc)), "log": log_facts(arm.kind, ""), "seconds": 0}
    records = [{**model_servers.new_record(), "index": i, "cut_off": False} for i in range(level)]
    threads: list[threading.Thread] = []
    try:
        warm = warm_up(arm, url, START_S)
        if warm["error"]:
            tail = log_path.read_text(errors="replace")[-3000:] if log_path.exists() else ""
            facts.update(start_failure(f"{tail}\n{warm['error_message']}"))
        else:
            facts["paused_before"] = read_server(host, arm, url, 0).get("paused")
            barrier = threading.Barrier(level)

            def ask(i: int) -> None:
                body = model_servers.request_body(
                    arm.api,
                    arm.model,
                    messages_for(prompts[i], level, i),
                    max_tokens,
                    sampling(arm),
                )
                barrier.wait()
                model_servers.send(url, arm.api, body, records[i])

            threads = [threading.Thread(target=ask, args=(i,), daemon=True) for i in range(level)]
            sent = time.monotonic()
            for thread in threads:
                thread.start()
            with Path(f"{base}-readings.jsonl").open("w", encoding="utf-8") as sink:
                while True:
                    done = not any(t.is_alive() for t in threads)
                    # one more reading after the last answer, for the paused counter
                    row = read_server(host, arm, url, time.monotonic() - sent)
                    facts["readings"].append(row)
                    sink.write(json.dumps(row) + "\n")
                    sink.flush()
                    if done or time.monotonic() - sent >= host.cut_off_s:
                        break
                    time.sleep(host.interval_s)
            for record, thread in zip(records, threads, strict=True):
                if thread.is_alive():
                    record["cut_off"] = facts["cut_off"] = True
    finally:
        host.stop(url)
    for thread in threads:
        thread.join(timeout=60)
    if threads:
        facts["requests"] = [dict(r) for r in records]
        Path(f"{base}-requests.jsonl").write_text(
            "".join(json.dumps(r) + "\n" for r in facts["requests"]), encoding="utf-8"
        )
    text = log_path.read_text(errors="replace") if log_path.exists() else ""
    facts["log"] = log_facts(arm.kind, text)
    facts["seconds"] = round(time.monotonic() - began)
    return facts


def safe_level(host: Any, arm: Arm, level: int, *args: Any) -> dict[str, Any]:
    """A level that crashes is an "error" level; the others still run."""
    try:
        return run_level(host, arm, level, *args)
    except Exception as exc:
        print(f"{arm.name} at {level} crashed: {exc!r}", flush=True)
        return {
            "arm": arm.name,
            "kind": arm.kind,
            "context": arm.context,
            "level": level,
            "start": "error",
            "start_message": repr(exc)[:600],
            "requests": [],
            "readings": [],
            "log": log_facts(arm.kind, ""),
            "seconds": 0,
        }


def others_tokens(done: list[dict[str, Any]], arm: str, level: int) -> dict[int, int]:
    counts: dict[int, int] = {}
    for facts in done:
        if facts["arm"] != arm and facts["level"] == level:
            for r in facts["requests"]:
                if r["prompt_tokens"] is not None:
                    counts[r["index"]] = max(counts.get(r["index"], 0), r["prompt_tokens"])
    return counts


def judge(done: list[dict[str, Any]], facts: dict[str, Any], out: Path) -> str:
    result, reasons = verdict(facts, others_tokens(done, facts["arm"], facts["level"]))
    facts["verdict"], facts["reasons"] = result, reasons
    keep = {k: v for k, v in facts.items() if k not in ("requests", "readings")}
    path = out / f"{facts['arm']}-{facts['level']}-verdict.json"
    path.write_text(json.dumps(keep, indent=2), encoding="utf-8")
    print(f"{facts['arm']} at {facts['level']}: {result} {'; '.join(reasons)}", flush=True)
    return result


def impossible_load(host: Any, out: Path) -> str:
    """Ollama with 96 x 8,192 tokens allowed cannot fit; does the notebook see that?"""
    arm, level = ARMS[2], 96
    log_path = out / "impossible-server.log"
    url = None
    try:
        url = host.start(arm, level, log_path, False)
        warm = warm_up(arm, url, host.impossible_s)
        row = read_server(host, arm, url, 0)
        log = log_facts("ollama", log_path.read_text(errors="replace") if log_path.exists() else "")
        text = (
            f"size_vram {row.get('size_vram')} of {row.get('size')}, "
            f"layers on the card {log['layers_on_card']} of {log['layers']}, "
            f"error: {warm['error_message']}"
        )
    except Exception as exc:
        text = f"failed: {exc!r}"[:400]
    finally:
        if url:
            host.stop(url)
    (out / "impossible.txt").write_text(text + "\n", encoding="utf-8")
    return text


# --- the printed summary -------------------------------------------------------------------


def spread(values: list[float], *points: int) -> str:
    """The given percentiles, 0 to 100; 50 is the median."""
    if not values:
        return "-"
    return "/".join(
        f"{statistics.median(values) if p == 50 else measuring.percentile(values, p / 100):.3g}"
        for p in points
    )


def level_line(facts: Mapping[str, Any]) -> str:
    head = f"{facts['arm']} {facts['level']}: {facts['verdict']}"
    if facts["start"] != "ok":
        return f"{head} | {facts['reasons'][0][:200]}"
    requests, readings = facts["requests"], facts["readings"]

    def top(key: str) -> float | None:
        return max((x[key] for x in readings if x.get(key) is not None), default=None)

    first = [r["t_first_token"] for r in requests if r["t_first_token"] is not None]
    speed = [v for r in requests if (v := model_servers.decode_tps(r)) is not None]
    tokens = [float(r["prompt_tokens"]) for r in requests if r["prompt_tokens"] is not None]
    parts = [
        head,
        f"failed {sum(r['error'] and not r['cut_off'] for r in requests)}",
        f"cut off {sum(r['cut_off'] for r in requests)}",
        f"prompt {spread(tokens, 0, 50, 100)}",
        f"full {sum(r['output_tokens'] >= facts['max_tokens'] for r in requests)}",
    ]
    if facts["kind"] == "vllm":
        used = top("kv_use")
        parts += [
            f"running {top('running')} paused {top('paused')}",
            f"kv {'-' if used is None else format(used, '.0%')}",
        ]
    else:
        size, vram = top("size"), top("size_vram")
        parts += [
            f"busy {facts['log']['peak_busy_slots']}",
            f"vram {'-' if vram is None else round(vram / 2**20)}/"
            f"{'-' if size is None else round(size / 2**20)} MiB",
        ]
    missing = sum("missing" in x or None in x.values() for x in readings)
    parts += [
        f"card {top('card_mib')} MiB",
        f"first token p50/max {spread(first, 50, 100)} s",
        f"tok/s p50 {spread(speed, 50)}",
        f"{facts['seconds']} s",
        f"missing {missing}/{len(readings)}",
    ]
    return " | ".join(parts)


EVIDENCE = {
    "vllm": (
        "LLM engine",
        "backend on",  # "Using Triton backend on V1 engine."
        "FlashInfer",
        "KV cache",
        "Maximum concurrency",
        "max_num_batched_tokens",
    ),
    "ollama": ("n_slots", "new slot", "offloaded", "processing task", "stop processing", "truncat"),
}


def evidence(kind: str, log_path: Path) -> list[str]:
    """One log line for each thing the reviewer has to see, or that it is not there."""
    if not log_path.exists():
        return [f"{kind}: no log"]
    lines = log_path.read_text(errors="replace").splitlines()
    out = []
    for word in EVIDENCE[kind]:
        found = next((line for line in lines if word.lower() in line.lower()), None)
        out.append(f"{kind} '{word}': {found.strip()[-220:] if found else 'no line'}")
    return out


def prompt_check(done: list[dict[str, Any]]) -> str:
    """Only prompts that at least two arms counted are compared."""
    counts: dict[tuple[int, int], list[int]] = {}
    for facts in done:
        for r in facts["requests"]:
            if r["prompt_tokens"] is not None:
                counts.setdefault((facts["level"], r["index"]), []).append(r["prompt_tokens"])
    compared = [v for v in counts.values() if len(v) > 1]
    differ = sum(len(set(v)) > 1 for v in compared)
    largest = max((max(v) for v in counts.values()), default=None)
    return f"prompts counted differently by two arms: {differ}/{len(compared)}, largest {largest}"


def show(lines: list[str], path: Path) -> None:
    text = "\n".join(["===== COPY FROM HERE =====", *lines, "===== COPY TO HERE ====="])
    path.write_text(text + "\n", encoding="utf-8")
    print(text, flush=True)


# --- the two stages ------------------------------------------------------------------------


def machine(versions: Mapping[str, str]) -> dict[str, Any]:
    query = ["nvidia-smi", "--query-gpu=name,driver_version,memory.total", "--format=csv,noheader"]
    try:
        cards = subprocess.run(query, capture_output=True, text=True, timeout=30).stdout.strip()
    except Exception as exc:
        cards = f"missing: {exc}"
    try:
        memory = Path("/proc/meminfo").read_text().splitlines()[0]
    except OSError:
        memory = "missing"
    return {
        "machine": "Kaggle",
        "cards": cards.splitlines(),
        "card used": 0,
        "processor": measuring.cpu_info(),
        "memory": memory,
        "python": platform.python_version(),
        "versions": dict(versions),
        "vllm model": vllm_revision(),
    }


def vllm_revision() -> str:
    """The revision of the weights in the Hugging Face cache, once they were downloaded."""
    folder = Path.home() / ".cache/huggingface/hub" / f"models--{VLLM_MODEL.replace('/', '--')}"
    found = sorted(p.name for p in folder.glob("snapshots/*"))
    return f"{VLLM_MODEL} {' '.join(found) or 'revision not found'}"


def read_prompts(path: Path) -> list[dict]:
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != PROMPTS_SHA256:
        raise SystemExit(f"prompts.jsonl has sha256 {digest}, not {PROMPTS_SHA256}")
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def check(host: Any, prompts: list[dict], root: Path) -> None:
    out = root / "check"
    out.mkdir(parents=True, exist_ok=True)
    versions = host.install(out)
    (root / "versions.json").write_text(json.dumps(versions, indent=2), encoding="utf-8")
    done: list[dict[str, Any]] = []
    debug = False
    for arm in ARMS:
        for level in LEVELS["check"]:
            args = (MAX_TOKENS["check"], prompts, out)
            facts = safe_level(host, arm, level, *args, debug)
            # Ollama writes the slot lines at this level, as far as its source shows; if not,
            # turn its debug log on for all its levels and repeat this one.
            no_lines = facts["start"] == "ok" and facts["log"].get("peak_busy_slots") is None
            if arm.kind == "ollama" and not debug and no_lines:
                debug = True
                facts = safe_level(host, arm, level, *args, debug)
            judge(done, facts, out)
            done.append(facts)
    (root / "settings.json").write_text(json.dumps({"ollama_debug": debug}), encoding="utf-8")
    impossible = impossible_load(host, out)
    for facts in done:  # again, now that every arm has its prompt counts
        judge(done, facts, out)
    (root / "machine.json").write_text(json.dumps(machine(versions), indent=2), encoding="utf-8")
    lines = [f"check stage, answers of at most {MAX_TOKENS['check']} tokens, not results"]
    lines += [level_line(f) for f in done]
    lines += [prompt_check(done), f"ollama debug log: {'on' if debug else 'off'}"]
    for kind, name in (("vllm", "V-32"), ("ollama", "O4-32")):
        lines += evidence(kind, out / f"{name}-server.log")
    lines += evidence("ollama", out / "O8-32-server.log")[:2]
    lines += [f"impossible load (96 x 8192): {impossible}"]
    show(lines, out / "summary.txt")


def run(host: Any, prompts: list[dict], root: Path) -> None:
    out = root / "run"
    out.mkdir(parents=True, exist_ok=True)
    settings = root / "settings.json"
    if not settings.exists():
        raise SystemExit("no settings.json: the check stage did not finish")
    debug = json.loads(settings.read_text(encoding="utf-8"))["ollama_debug"]
    done: list[dict[str, Any]] = []
    for arm in ARMS:
        verdicts: dict[int, str] = {}
        while (level := next_level(verdicts)) is not None:
            facts = safe_level(host, arm, level, MAX_TOKENS["run"], prompts, out, debug)
            verdicts[level] = judge(done, facts, out)
            done.append(facts)
    lines = [f"run stage, answers of {MAX_TOKENS['run']} tokens"]
    for facts in done:  # the first arm had nothing to compare its prompts with until now
        judge(done, facts, out)
        lines.append(level_line(facts))
        if facts["requests"]:
            ok, first, speed = usable(facts["requests"])
            lines.append(f"  usable {ok}: first token in 2 s {first:.0%}, 5 tok/s {speed:.0%}")
    reached = {
        arm.name: capacity({f["level"]: f["verdict"] for f in done if f["arm"] == arm.name})
        for arm in ARMS
    }
    lines += [prompt_check(done), f"capacity: {json.dumps(reached)}"]
    (out / "capacity.json").write_text(json.dumps(reached), encoding="utf-8")
    show(lines, out / "summary.txt")


def main(argv: list[str] | None = None, host: Any = None) -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--stage", choices=["check", "run"], required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--prompts", type=Path, default=HERE / "prompts.jsonl")
    args = p.parse_args(argv)
    prompts = read_prompts(args.prompts)
    args.out.mkdir(parents=True, exist_ok=True)
    {"check": check, "run": run}[args.stage](host or Kaggle(), prompts, args.out)


if __name__ == "__main__":
    main()
