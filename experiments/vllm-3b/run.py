"""Ollama against vLLM with Qwen2.5 3B on one T4, at 1 and 16 requests in flight (#677).

Plan: docs/benchmarks/vllm-3b.md; it fixes the settings, the stages, what makes a cell valid and
what is reported. The notebook runs `--stage check` in its first cell. After a person reviewed the
summary, each press of play on the second cell runs `--stage next`: the first round that has no
valid result yet. Needs kaggle_steps.py, measuring.py, model_servers.py and prompts.jsonl beside it.
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import subprocess
import sys
import threading
import time
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.append(str(HERE.parent / "shared"))  # in the notebook the shared files are beside this one

import measuring  # noqa: E402
import model_servers  # noqa: E402

PROMPTS_SHA256 = "fe229f2ef7fe39a70e973dfd470c2620179f4b4e1106fa94394b909414a5c0f0"
NONCE = "677"
VLLM_MODEL = "Qwen/Qwen2.5-3B-Instruct-AWQ"
OLLAMA_MODEL = "qwen2.5:3b-instruct"
API = {"vllm": "openai", "ollama": "ollama"}
SERVED = {"vllm": "qwen", "ollama": OLLAMA_MODEL}
URLS = {"vllm": "http://127.0.0.1:8000", "ollama": "http://127.0.0.1:11434"}
IN_FLIGHT = 16
MAX_TOKENS = 512
CACHED_LIMIT = 219  # the shared instructions plus one block, as in the 0.5B test
START_S = 1200  # the first start of a server also downloads its model
# The app sends vLLM no penalty, so it would take the model's own, which is 1.05 for 3B.
VLLM_EXTRA = {"repetition_penalty": 1.1, "top_k": 20}
CHECK = ((1, 2), (IN_FLIGHT, IN_FLIGHT))  # (requests in flight, prompts)
# Round -> servers in order, and the levels each one runs.
ROUNDS: dict[int, tuple[tuple[str, str], tuple[tuple[int, int], ...]]] = {
    1: (("vllm", "ollama"), ((1, 64), (IN_FLIGHT, 208))),
    2: (("ollama", "vllm"), ((IN_FLIGHT, 208),)),
    3: (("vllm", "ollama"), ((IN_FLIGHT, 208),)),
}


def sampling(kind: str) -> dict[str, Any]:
    extra = VLLM_EXTRA if kind == "vllm" else {}
    return {**model_servers.APP_SAMPLING[API[kind]], **extra}


def command(kind: str) -> tuple[list[str], dict[str, str], str]:
    """The server's command, environment and the address that answers once it is ready."""
    if kind == "vllm":
        cmd = [model_servers.VLLM, "serve", VLLM_MODEL]
        cmd += ["--quantization", "awq", "--dtype", "half", "--max-model-len", "8192"]
        cmd += ["--gpu-memory-utilization", "0.85", "--max-num-seqs", str(IN_FLIGHT)]
        cmd += ["--enable-prompt-tokens-details", "--port", "8000"]
        cmd += ["--served-model-name", SERVED[kind]]
        return cmd, model_servers.server_env(), f"{URLS[kind]}/v1/models"
    settings = {
        "OLLAMA_HOST": "127.0.0.1:11434",
        "OLLAMA_NUM_PARALLEL": str(IN_FLIGHT),
        "OLLAMA_CONTEXT_LENGTH": "8192",
        "OLLAMA_KEEP_ALIVE": "60m",
    }
    env = model_servers.server_env(settings)
    return [model_servers.OLLAMA, "serve"], env, f"{URLS[kind]}/api/tags"


class Servers:
    """The real servers. A test replaces this with fake ones."""

    def __init__(self) -> None:
        self.procs: dict[str, subprocess.Popen[bytes]] = {}

    def install(self, out: Path) -> dict[str, str]:
        versions = {
            "vllm, torch, flashinfer": model_servers.install_vllm(),
            "ollama": model_servers.install_ollama(),
        }
        url = self.start("ollama", out / "pull-server.log")
        try:
            versions["ollama model"] = model_servers.pull_ollama(url, OLLAMA_MODEL)
        finally:
            self.stop("ollama")
        return versions

    def start(self, kind: str, log_path: Path) -> str:
        cmd, env, ready = command(kind)
        self.procs[kind] = model_servers.launch(cmd, env, ready, log_path, START_S)
        return URLS[kind]

    def stop(self, kind: str) -> None:
        model_servers.stop(self.procs.pop(kind))

    def paused(self, url: str) -> float | None:
        """How many requests vLLM has paused (preempted) since it started; None when unread."""
        try:
            text = model_servers.get(f"{url}/metrics", timeout=5)
        except Exception:
            return None
        found = re.findall(
            r"^vllm:num_preemptions(?:_total)?(?:\{[^}]*\})?\s+(\S+)", text, re.MULTILINE
        )
        return sum(float(v) for v in found) if found else None

    def gpu_used(self) -> int | None:
        return model_servers.gpu_used()

    def machine(self, versions: Mapping[str, str]) -> dict[str, Any]:
        return model_servers.machine_facts(versions, VLLM_MODEL)


class PeakMemory:
    """The largest memory use of the card while the block ran, in MiB."""

    def __init__(self, read: Any, interval: float = 1) -> None:
        self.read, self.interval, self.peak = read, interval, None
        self.done = threading.Event()
        self.thread = threading.Thread(target=self.poll, daemon=True)

    def poll(self) -> None:
        while True:
            used = self.read()
            if used is not None and (self.peak is None or used > self.peak):
                self.peak = used
            if self.done.wait(self.interval):
                return

    def __enter__(self) -> PeakMemory:
        self.thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self.done.set()
        self.thread.join()


def ask(url: str, kind: str, messages: list[dict]) -> dict[str, Any]:
    body = model_servers.request_body(API[kind], SERVED[kind], messages, MAX_TOKENS, sampling(kind))
    return model_servers.send(url, API[kind], body)


def run_level(
    host: Any, url: str, kind: str, level: int, prompts: list[dict], records_path: Path
) -> dict[str, Any]:
    """`level` warm-ups at once, then every prompt with `level` requests in flight."""

    def messages(index: int, name: object) -> list[dict]:
        row = prompts[index % len(prompts)]["messages"]
        return model_servers.with_nonce(row, NONCE, name, index)

    with ThreadPoolExecutor(max_workers=level) as pool:
        list(pool.map(lambda i: ask(url, kind, messages(i, f"warm-{level}")), range(level)))

    lock = threading.Lock()
    with records_path.open("w", encoding="utf-8") as out, PeakMemory(host.gpu_used) as memory:
        begun = time.perf_counter()

        def one(index: int) -> dict[str, Any]:
            sent = time.perf_counter() - begun
            rec = {"index": index, "sent": sent, **ask(url, kind, messages(index, level))}
            with lock:  # save as it comes, so a crash keeps what was measured
                out.write(json.dumps(rec) + "\n")
                out.flush()
            return rec

        with ThreadPoolExecutor(max_workers=level) as pool:
            records = list(pool.map(one, range(len(prompts))))
        wall = time.perf_counter() - begun
    return {"level": level, "wall_s": wall, "peak_mib": memory.peak, "records": records}


def speeds(records: list[dict[str, Any]], wall_s: float) -> dict[str, Any]:
    """What the plan reports for one server at one level. Times inside a record count from its
    own `sent`; `sent` counts from the start of the level."""
    ok = [r for r in records if not r["error"]]
    if not ok:
        return {"answers": 0}
    busy = max(r["sent"] for r in records)  # until the last prompt is sent
    done_busy = sum(1 for r in ok if r["sent"] + r["t_total"] <= busy)
    tokens_busy = 0.0
    for r in ok:  # each answer's tokens spread evenly from its first token to its last
        first, last = r["sent"] + r["t_first_token"], r["sent"] + r["t_last"]
        if last > first:
            share = max(0.0, min(last, busy) - first) / (last - first)
        else:
            share = 1.0 if first <= busy else 0.0
        tokens_busy += r["output_tokens"] * share
    lengths = [r["output_tokens"] for r in ok]
    first_token = [r["t_first_token"] for r in ok]
    writing = [v for r in ok if (v := model_servers.decode_tps(r)) is not None]
    return {
        "answers": len(ok),
        "wall_s": wall_s,
        "requests_per_s": len(ok) / wall_s,
        "tokens_per_s": sum(lengths) / wall_s,
        "busy_s": busy,
        "busy_requests_per_s": done_busy / busy if busy > 0 else None,
        "busy_tokens_per_s": tokens_busy / busy if busy > 0 else None,
        "answer_tokens_mean": statistics.fmean(lengths),
        "answer_tokens_median": statistics.median(lengths),
        "hit_limit": sum(1 for r in ok if r["finish_reason"] == "length"),
        "first_token_p50": measuring.percentile(first_token, 0.50),
        "first_token_p95": measuring.percentile(first_token, 0.95),
        "writing_tps_median": statistics.median(writing) if writing else None,
    }


def log_faults(kind: str, text: str) -> list[str]:
    """What the server log does not show, or shows that must not be there."""
    faults = []
    if kind == "vllm":
        if "V1 LLM engine" not in text:
            faults.append("the log does not show the V1 engine")
        if not re.search(r"triton.*backend|backend.*triton", text, re.IGNORECASE):
            faults.append("the log does not show the Triton backend")
        if "Using FlashInfer" not in text:
            faults.append("the log does not show FlashInfer sampling")
        return faults
    slots = re.findall(r"n_slots = (\d+), n_ctx_slot = (\d+)", text)
    if not slots or slots[-1] != (str(IN_FLIGHT), "8192"):
        faults.append(f"slots in the log: {slots[-1] if slots else 'no line'}, not 16 of 8192")
    layers = re.findall(r"offloaded\s+(\d+)/(\d+)\s+layers to GPU", text)
    if not layers or layers[-1][0] != layers[-1][1]:
        faults.append(f"layers on the card: {layers[-1] if layers else 'no line'}")
    cut = [
        line
        for line in text.splitlines()
        if "truncat" in line.lower() and not re.search(r"truncated = 0\b", line)
    ]
    if cut:
        faults.append(f"cut prompt in the log: {cut[0][-200:]}")
    return faults


def request_faults(cells: Mapping[tuple[str, int], list[dict[str, Any]]]) -> list[str]:
    """The checks on the requests: none failed, equal prompt counts, little cached."""
    faults = []
    for (kind, level), records in cells.items():
        name = f"{kind} at {level}"
        if failed := [r for r in records if r["error"]]:
            faults.append(f"{name}: {len(failed)} failed, e.g. {failed[0]['error_message']}")
        # A server leaves the count out when it is 0; with no count at all it cannot be checked.
        cached = [r["cached_tokens"] for r in records if r["cached_tokens"] is not None]
        if not cached:
            faults.append(f"{name}: no cached token count was reported")
        elif max(cached) > CACHED_LIMIT:
            faults.append(f"{name}: {max(cached)} cached prompt tokens in one request")
    for level in sorted({level for _, level in cells}):
        counts = [
            {r["index"]: r["prompt_tokens"] for r in cells.get((kind, level), [])}
            for kind in ("vllm", "ollama")
        ]
        indexes = counts[0].keys() | counts[1].keys()
        differ = [
            i for i in indexes if counts[0].get(i) is None or counts[0].get(i) != counts[1].get(i)
        ]
        if differ:
            faults.append(f"at {level}: prompt token counts differ for {len(differ)} requests")
    return faults


def run_round(
    host: Any,
    prompts: list[dict],
    out: Path,
    order: tuple[str, ...],
    levels: tuple[tuple[int, int], ...],
) -> dict[str, Any]:
    out.mkdir(parents=True, exist_ok=True)
    cells: dict[tuple[str, int], list[dict[str, Any]]] = {}
    rows: list[dict[str, Any]] = []
    faults: list[str] = []
    for kind in order:
        log_path = out / f"{kind}-server.log"
        url = host.start(kind, log_path)
        try:
            for level, count in levels:
                path = out / f"{kind}-{level}-requests.jsonl"
                result = run_level(host, url, kind, level, prompts[:count], path)
                records = result.pop("records")
                cells[kind, level] = records
                row = {"server": kind, **result, **speeds(records, result["wall_s"])}
                rows.append(row)
                (out / "speeds.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")
                print(line(row), flush=True)
            if kind == "vllm" and (paused := host.paused(url)) != 0:
                faults.append(f"vllm paused requests: {'unread' if paused is None else paused}")
        finally:
            host.stop(kind)
        log = log_path.read_text(errors="replace") if log_path.exists() else ""
        faults += [f"{kind}: {f}" for f in log_faults(kind, log)]
    faults += request_faults(cells)
    return {"order": list(order), "valid": not faults, "faults": faults, "speeds": rows}


def line(row: Mapping[str, Any]) -> str:
    head = f"{row['server']} at {row['level']}"
    if not row["answers"]:
        return f"{head}: no answer"

    def f(key: str, digits: int = 2) -> str:
        value = row.get(key)
        return "-" if value is None else f"{value:.{digits}f}"

    return (
        f"{head}: {f('requests_per_s')} req/s, {f('tokens_per_s', 1)} tok/s over "
        f"{f('wall_s', 0)} s; busy part ({f('busy_s', 0)} s) {f('busy_requests_per_s')} req/s, "
        f"{f('busy_tokens_per_s', 1)} tok/s; answers mean {f('answer_tokens_mean', 0)} / median "
        f"{f('answer_tokens_median', 0)} tokens, {row['hit_limit']} of {row['answers']} hit "
        f"{MAX_TOKENS}; first token p50 {f('first_token_p50')} s, p95 {f('first_token_p95')} s; "
        f"writing {f('writing_tps_median', 1)} tok/s per request; card peak {row['peak_mib']} MiB"
    )


def report(title: str, result: Mapping[str, Any], path: Path) -> None:
    lines = [title, *[line(row) for row in result["speeds"]]]
    lines += ["VALID" if result["valid"] else "NOT VALID, so this has no result:"]
    lines += [f"  {fault}" for fault in result["faults"]]
    text = "\n".join(lines)
    path.write_text(text + "\n", encoding="utf-8")
    print(text, flush=True)


def check(host: Any, prompts: list[dict], root: Path) -> None:
    out = root / "check"
    out.mkdir(parents=True, exist_ok=True)
    versions = host.install(out)
    (root / "versions.json").write_text(json.dumps(versions, indent=2), encoding="utf-8")
    begun = time.perf_counter()
    result = run_round(host, prompts, out, ("vllm", "ollama"), CHECK)
    (root / "machine.json").write_text(
        json.dumps(host.machine(versions), indent=2), encoding="utf-8"
    )
    (out / "result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    title = (
        f"check stage, not results (took {time.perf_counter() - begun:.0f} s after installation)"
    )
    report(title, result, out / "summary.txt")


def next_round(root: Path) -> int | None:
    for number in ROUNDS:
        path = root / f"round{number}" / "result.json"
        if not path.exists() or not json.loads(path.read_text(encoding="utf-8"))["valid"]:
            return number
    return None


def keep_old(out: Path) -> None:
    """Move an earlier, unfinished or invalid try of a round out of the way; never overwrite it."""
    if not out.exists():
        return
    number = 1
    while (old := out.with_name(f"{out.name}-old{number}")).exists():
        number += 1
    out.rename(old)


def run_next(host: Any, prompts: list[dict], root: Path) -> None:
    if not (root / "check" / "result.json").exists():
        raise SystemExit("no check result: the first cell did not finish")
    number = next_round(root)
    if number is None:
        print("all three rounds have a valid result: nothing to run")
        return
    out = root / f"round{number}"
    keep_old(out)
    order, levels = ROUNDS[number]
    result = run_round(host, prompts, out, order, levels)
    (out / "result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    report(f"round {number}, {' then '.join(order)}", result, out / "summary.txt")


def main(argv: list[str] | None = None, host: Any = None) -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--stage", choices=["check", "next"], required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--prompts", type=Path, default=HERE / "prompts.jsonl")
    args = p.parse_args(argv)
    prompts = model_servers.read_prompts(args.prompts, PROMPTS_SHA256)
    args.out.mkdir(parents=True, exist_ok=True)
    {"check": check, "next": run_next}[args.stage](host or Servers(), prompts, args.out)


if __name__ == "__main__":
    main()
