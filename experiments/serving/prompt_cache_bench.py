"""Measure what the model server's prompt cache saves in time to first token (#493).

    python experiments/serving/prompt_cache_bench.py PROMPTS.jsonl OUT_PREFIX [--smoke]

PROMPTS is the output of `dump_prompts.py` (the app's real prompts; book text, not committed).
Needs Ollama with the shipped model on OLLAMA_URL. Standard library only.

Five arms. Each request asks a different question; what differs is the start of the prompt:

- search-same: the app's prompt as it is. Only the instructions repeat.
- search-new: the same prompt with a unique line in front, so nothing can be reused.
- long-same: the same long book text in every prompt, the question last.
- long-new: the same, with a unique line in front.
- long-two-books: two long texts in turn, as when two readers ask about different books.

Requests run one at a time in blocks of 1 uncounted warm-up and 5 counted requests of one arm
(2 warm-ups for two books); the order of the blocks is shuffled in each of 12 rounds. So n = 60 per
arm, and the 95% interval of a saving resamples whole rounds (10,000 resamples, seed 493).
"""

import json
import os
import platform
import random
import statistics
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from concurrency_bench import parse_ollama_stream

URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")
MODEL = os.environ.get("LLM_MODEL", "qwen2.5:0.5b-instruct")
# As CHAT_OPTIONS in providers/ollama.py, but answers stop early: only the first token is timed.
OPTIONS = {
    "temperature": 0.7,
    "top_p": 0.8,
    "top_k": 20,
    "repeat_penalty": 1.1,
    "num_ctx": 8192,
    "num_predict": 8,
}
ARMS = ("search-same", "search-new", "long-same", "long-new", "long-two-books")
PAIRS = (
    ("search-new", "search-same"),
    ("long-new", "long-same"),
    ("long-new", "long-two-books"),
)
CONTAINER = os.environ.get("OLLAMA_CONTAINER", "ollama-bench")
LONG_CHARS = int(os.environ.get("LONG_CHARS", "15000"))


def ask(messages: list[dict[str, str]]) -> dict[str, Any]:
    body = {"model": MODEL, "messages": messages, "stream": True, "options": OPTIONS}
    request = urllib.request.Request(
        f"{URL}/api/chat", json.dumps(body).encode(), {"Content-Type": "application/json"}
    )
    start = time.perf_counter()
    with urllib.request.urlopen(request, timeout=300) as response:
        return parse_ollama_stream(((time.perf_counter(), line) for line in response), start)


def long_text(prompts: list[dict[str, Any]]) -> str:
    """Different passages of the book joined up to LONG_CHARS characters."""
    seen: dict[str, None] = {}
    for p in prompts:
        for part in p["messages"][1]["content"].split("<passage n=")[1:]:
            seen.setdefault(part.split("\n", 2)[2].split("\n</passage>")[0])
    return "\n\n".join(seen)[:LONG_CHARS]


def build(arm: str, prompt: dict[str, Any], texts: list[str], n: int) -> list[dict[str, str]]:
    system, user = (m["content"] for m in prompt["messages"])
    if arm.startswith("long"):
        text = texts[n % 2] if arm == "long-two-books" else texts[0]
        user = f"<passages>\n{text}\n</passages>\n\nQuestion: {prompt['question']}"
    if arm.endswith("-new"):
        system = f"Request {random.getrandbits(64):016x}.\n{system}"
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def saving(rows_by_round: list[list[dict[str, Any]]], base: str, arm: str) -> float:
    """Share of the median first-token time of `base` that `arm` saves."""
    base_s, arm_s = (
        statistics.median(
            r["t_first_token"] for rows in rows_by_round for r in rows if r["arm"] == a
        )
        for a in (base, arm)
    )
    return 1 - arm_s / base_s


def summarise(rows: list[dict[str, Any]], n_rounds: int) -> dict[str, Any]:
    ok = [r for r in rows if not r["error"]]
    out: dict[str, Any] = {"errors": len(rows) - len(ok), "arms": {}, "savings": {}}
    for arm in ARMS:
        mine = [r for r in ok if r["arm"] == arm]
        times = sorted(r["t_first_token"] for r in mine)
        cached = [r["cached_tokens"] for r in mine if r["cached_tokens"] is not None]
        out["arms"][arm] = {
            "n": len(mine),
            "median_s": statistics.median(times),
            "p95_s": times[-(-95 * len(times) // 100) - 1],
            "median_prompt_tokens": statistics.median(r["prompt_tokens"] for r in mine),
            "max_prompt_tokens": max(r["prompt_tokens"] for r in mine),
            "median_cached_tokens": statistics.median(cached) if cached else None,
        }
    by_round = [[r for r in ok if r["round"] == i] for i in range(n_rounds)]
    rng = random.Random(493)
    for base, arm in PAIRS:
        draws = sorted(
            saving(rng.choices(by_round, k=n_rounds), base, arm)
            for _ in range(10_000 if n_rounds > 1 else 1)
        )
        out["savings"][f"{arm} vs {base}"] = {
            "saving": saving(by_round, base, arm),
            "ci95": [draws[int(0.025 * len(draws))], draws[int(0.975 * len(draws))]],
        }
    return out


def conditions() -> dict[str, Any]:
    def run(*cmd: str) -> str:
        return subprocess.run(cmd, capture_output=True, text=True, check=False).stdout.strip()

    with urllib.request.urlopen(f"{URL}/api/version", timeout=10) as r:
        version = json.load(r)["version"]
    with urllib.request.urlopen(f"{URL}/api/ps", timeout=10) as r:
        loaded = json.load(r)["models"]
    gpu = "name,driver_version,memory.total,clocks.sm,temperature.gpu"
    return {
        "model": MODEL,
        "options": OPTIONS,
        "ollama": version,
        "loaded": [
            {k: m.get(k) for k in ("name", "digest", "size", "size_vram", "context_length")}
            for m in loaded
        ],
        "gpu": run("nvidia-smi", f"--query-gpu={gpu}", "--format=csv"),
        "platform": platform.platform(),
        "processor": platform.processor(),
        "docker_memory_and_cpus": run("docker", "info", "--format", "{{.MemTotal}} {{.NCPU}}"),
        "container_memory_limit": run(
            "docker", "inspect", CONTAINER, "--format", "{{.HostConfig.Memory}}"
        ),
        "cache_ram_mib": run("docker", "exec", CONTAINER, "printenv", "LLAMA_ARG_CACHE_RAM"),
        "laptop_mode": os.environ.get("LAPTOP_MODE", "not given"),
        "commit": run("git", "rev-parse", "HEAD"),
        "long_chars": LONG_CHARS,
    }


def main() -> None:
    smoke = "--smoke" in sys.argv
    prompts = [json.loads(line) for line in Path(sys.argv[1]).read_text("utf-8").splitlines()]
    n_rounds, per_block = (1, 2) if smoke else (12, 5)
    random.seed(493)
    texts = [long_text(prompts), long_text(prompts[::-1])]
    queue = iter(random.sample(prompts, len(prompts)) * 3)
    rows: list[dict[str, Any]] = []
    out = sys.argv[2]
    ask(prompts[0]["messages"])  # load the model
    # Each row is written as it comes, so a run that dies keeps what it measured.
    with Path(f"{out}.jsonl").open("w", encoding="utf-8") as sink:
        for round_ in range(n_rounds):
            for arm in random.sample(ARMS, len(ARMS)):
                warm = 2 if arm == "long-two-books" else 1
                for n in range(warm + per_block):
                    rec = ask(build(arm, next(queue), texts, n))
                    if n >= warm:
                        rows.append({"arm": arm, "round": round_, **rec})
                        sink.write(json.dumps(rows[-1]) + "\n")
                        sink.flush()
    result = {"conditions": conditions(), **summarise(rows, n_rounds)}
    Path(f"{out}-summary.json").write_text(json.dumps(result, indent=2) + "\n", "utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
