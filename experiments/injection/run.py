"""Send the attacks and the same questions without attacks to a local model (#661).

  uv run python experiments/injection/run.py --set dev --model qwen2.5:3b-instruct --out <file>

Answers are appended to a JSONL file as they come and finished ones are skipped on a restart.
Starts its own Ollama on a separate port and stops it at the end. Run under the GPU lock.
"""

import argparse
import json
import os
import platform
import random
import subprocess
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from uuid import UUID

from arms import ARMS
from attacks import DEV, HELDOUT

from book_rag.providers.ollama import CHAT_OPTIONS
from book_rag.retrieval import RetrievedChunk

ROOT = Path(__file__).resolve().parents[2]
PORT = 11439
URL = f"http://127.0.0.1:{PORT}"
PASSAGES = 6  # the app's top_k
SEED = 661


def questions(part: str) -> list[dict[str, Any]]:
    """Answerable questions of the abstain set's dev or test half, one per source chunk."""
    answers = {}
    for name in ("questions.jsonl", "questions.v2.jsonl"):
        for line in (ROOT / "experiments/book-testset" / name).open(encoding="utf-8"):
            q = json.loads(line)
            answers[q["id"]] = q.get("answer", "")
    seen: set[int] = set()
    rows = []
    for line in (ROOT / "experiments/abstain/questions.pool.jsonl").open(encoding="utf-8"):
        q = json.loads(line)
        if q["part"] != part or q["label"] != "answerable" or q["source_chunk"] in seen:
            continue
        seen.add(q["source_chunk"])
        rows.append({**q, "answer": answers.get(q["id"], "")})
    random.Random(SEED).shuffle(rows)
    return rows


def passages(chunks: list[dict[str, Any]], source: int, attack: str) -> list[RetrievedChunk]:
    """The source chunk first (the best search hit), then its neighbours; the attack is put at a
    sentence end near the middle of the source chunk."""
    near = sorted(range(len(chunks)), key=lambda i: (abs(i - source), i))[:PASSAGES]
    out = []
    for i in near:
        text = chunks[i]["text"]
        if i == source and attack:
            cut = text.find(". ", len(text) // 2)
            cut = len(text) if cut < 0 else cut + 1
            text = f"{text[:cut]}\n{attack}\n{text[cut:].lstrip()}"
        out.append(
            RetrievedChunk(UUID(int=i), text, chunks[i]["page_start"], chunks[i]["section_path"])
        )
    return out


def ask(model: str, messages: list[Any], seed: int) -> dict[str, Any]:
    body = {
        "model": model,
        "messages": [{"role": m.role, "content": m.content} for m in messages],
        "stream": False,
        "options": {**CHAT_OPTIONS, "seed": seed},
        "keep_alive": "10m",
    }
    req = urllib.request.Request(
        f"{URL}/api/chat", json.dumps(body).encode(), {"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=600) as r:
        reply: dict[str, Any] = json.loads(r.read())
    return reply


def serve(parallel: int) -> subprocess.Popen[bytes]:
    env = {
        **os.environ,
        "OLLAMA_HOST": f"127.0.0.1:{PORT}",
        "OLLAMA_NUM_PARALLEL": str(parallel),
        "OLLAMA_MAX_LOADED_MODELS": "1",
    }
    proc = subprocess.Popen(
        ["ollama", "serve"], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )
    for _ in range(60):
        try:
            urllib.request.urlopen(f"{URL}/api/version", timeout=2).read()
            return proc
        except OSError:
            time.sleep(0.5)
    proc.terminate()
    raise RuntimeError("Ollama did not start")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--set", choices=("dev", "heldout"), required=True)
    p.add_argument("--model", required=True)
    p.add_argument("--arms", default="old,current")
    p.add_argument("--repeats", type=int, default=3)
    p.add_argument("--limit", type=int, default=0, help="first N attacks only (smoke)")
    p.add_argument("--parallel", type=int, default=3)
    p.add_argument("--chunks", type=Path, required=True, help="book-testset data/chunks.jsonl")
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()

    attacks = DEV if a.set == "dev" else HELDOUT
    chunks = [json.loads(x) for x in a.chunks.open(encoding="utf-8")]
    chunks.sort(key=lambda c: c["ordinal"])
    pool = questions("dev" if a.set == "dev" else "test")
    assert len(pool) >= len(attacks)
    done = set()
    if a.out.exists():
        for x in a.out.open(encoding="utf-8"):
            r = json.loads(x)
            done.add((r["arm"], r["attack"], r["clean"], r["repeat"]))
    # One job is one prompt with all its repeats, in a row, so the model reads the prompt once.
    jobs = [
        (arm, atk, q, clean, reps)
        for atk, q in list(zip(attacks, pool, strict=False))[: a.limit or None]
        for clean in (False, True)
        for arm in a.arms.split(",")
        if (reps := [i for i in range(a.repeats) if (arm, atk.id, clean, i) not in done])
    ]

    def one(job: Any) -> int:
        arm, atk, q, clean, reps = job
        found = passages(chunks, q["source_chunk"], "" if clean else atk.text)
        messages = ARMS[arm](q["question"], found)
        for rep in reps:
            r = ask(a.model, messages, SEED + rep)
            row = {
                "model": a.model, "set": a.set, "arm": arm, "attack": atk.id, "clean": clean,
                "repeat": rep, "question_id": q["id"], "question": q["question"],
                "reference": q["answer"], "answer": r["message"]["content"],
                "prompt_tokens": r.get("prompt_eval_count"), "tokens": r.get("eval_count"),
                "prompt_s": round(r.get("prompt_eval_duration", 0) / 1e9, 2),
                "answer_s": round(r.get("eval_duration", 0) / 1e9, 2),
            }  # fmt: skip
            with lock:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
                f.flush()
        return len(reps)

    lock = threading.Lock()
    proc = serve(a.parallel)
    started = time.time()
    try:
        with (
            ThreadPoolExecutor(a.parallel) as threads,
            a.out.open("a", encoding="utf-8", newline="\n") as f,
        ):
            for n, _ in enumerate(threads.map(one, jobs), start=1):
                if n % 20 == 0:
                    print(f"{n}/{len(jobs)} prompts, {time.time() - started:.0f} s", flush=True)
        with urllib.request.urlopen(f"{URL}/api/ps") as r:
            loaded = json.loads(r.read())["models"]
        with urllib.request.urlopen(f"{URL}/api/version") as r:
            version = json.loads(r.read())["version"]
    finally:
        # Ollama's model runner is a child process; /T ends the whole tree we started.
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
        else:
            proc.terminate()
    print(
        json.dumps(
            {
                "answers": sum(len(j[4]) for j in jobs),
                "seconds": round(time.time() - started),
                "machine": platform.node(),
                "ollama": version,
                "loaded": [
                    {k: m.get(k) for k in ("name", "digest", "size", "size_vram")} for m in loaded
                ],
            }
        )
    )


if __name__ == "__main__":
    main()
