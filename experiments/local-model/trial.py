"""Do larger answer models run on this PC next to the embedder, and do they answer better? (#287)

A screen on 12 questions about one English book, not a measurement of answer quality.

  python trial.py prompts BOOK.pdf       # asks the running app; saves its answers and its prompts
  python trial.py run MODEL [--ctx N]    # the same prompts straight to Ollama, one after another
      --app-sampling                     # with the values the app sends to every Ollama model
      --tag NAME                         # added to the result's file name, such as the machine

`prompts` needs the app at :8000 (sign-in by X-Dev-User) and Ollama at :11435, Compose project
q287. In `run`, each question is embedded first with bge-m3, as the app does, so the two models
compete for the graphics card as they would in use. The first question includes loading. The card's
clock and power state are read twice a second during each answer: a card stuck in a power-saving
state makes every time wrong, and nothing else in the result shows it.
"""

from __future__ import annotations

import argparse
import datetime
import json
import platform
import statistics
import subprocess
import sys
import threading
import time
import urllib.request
import uuid
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
OUT = HERE / "results"
API = "http://127.0.0.1:8000"
OLLAMA = "http://127.0.0.1:11435"
USER = {"X-Dev-User": "local-trial"}

# What each maker recommends without thinking; the 0.5B gets what the app sends today.
QWEN = {"temperature": 0.7, "top_p": 0.8, "top_k": 20}
SAMPLING: dict[str, dict[str, float]] = {
    "qwen2.5:0.5b": {**QWEN, "repeat_penalty": 1.1},
    "qwen2.5:3b": {**QWEN, "repeat_penalty": 1.05},
    "qwen3": QWEN,
    "gemma4": {"temperature": 1.0, "top_p": 0.95, "top_k": 64},
    "ministral": {"temperature": 0.05},
}

# What the app sends whatever the model: CHAT_OPTIONS in book_rag/providers/ollama.py.
APP_SAMPLING = {**QWEN, "repeat_penalty": 1.1}

IN_API = """
import asyncio, json, os, sys
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from book_rag.retrieval import RetrievedChunk
from book_rag_api.prompts import build_messages
async def main():
    rows = json.load(sys.stdin)
    engine = create_async_engine(os.environ["DATABASE_URL"])
    async with engine.connect() as c:
        for r in rows:
            chunks = []
            for i in r["citations"]:
                q = text("select text from chunks where id = :i")
                body = (await c.execute(q, {"i": i["chunk_id"]})).scalar_one()
                chunks.append(RetrievedChunk(id=i["chunk_id"], text=body, page=i["page"],
                                             section_path=i["section"]))
            title = r["title"]
            r["messages"] = [{"role": m.role, "content": m.content}
                             for m in build_messages(r["q"], title, chunks)]
    print(json.dumps(rows))
asyncio.run(main())
"""


def post(url: str, payload: dict[str, Any], headers: dict[str, str] | None = None) -> Any:
    head = {"Content-Type": "application/json", **(headers or {})}
    request = urllib.request.Request(url, json.dumps(payload).encode(), head)
    return urllib.request.urlopen(request, timeout=300)


def get(url: str) -> Any:
    with urllib.request.urlopen(urllib.request.Request(url, headers=USER), timeout=30) as r:
        return json.load(r)


def smi(fields: str) -> str:
    cmd = ["nvidia-smi", f"--query-gpu={fields}", "--format=csv,noheader,nounits"]
    return subprocess.run(cmd, capture_output=True, text=True, check=True).stdout.strip()


class CardLog:
    """Reads the card twice a second in the background, through one nvidia-smi process."""

    FIELDS = "clocks.gr,pstate,power.draw,temperature.gpu,utilization.gpu"

    def __init__(self) -> None:
        self.samples: list[tuple[float, list[str]]] = []
        cmd = ["nvidia-smi", f"--query-gpu={self.FIELDS}", "--format=csv,noheader,nounits"]
        self.process = subprocess.Popen([*cmd, "-lms", "500"], stdout=subprocess.PIPE, text=True)
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        assert self.process.stdout
        for line in self.process.stdout:
            self.samples.append((time.monotonic(), [v.strip() for v in line.split(",")]))

    def between(self, start: float, end: float) -> dict[str, Any]:
        """The samples taken while the card was at work (over half busy) in this time."""
        rows = [v for t, v in self.samples if start <= t <= end and float(v[4]) > 50]
        if not rows:
            return {"samples": 0}
        clocks = [int(v[0]) for v in rows]
        return {
            "samples": len(rows),
            "clock_mhz_median": int(statistics.median(clocks)),
            "clock_mhz_min": min(clocks),
            "power_states": sorted({v[1] for v in rows}),
            "power_w_max": max(float(v[2]) for v in rows),
            "temperature_c_max": max(int(v[3]) for v in rows),
        }


def save(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def upload(pdf: Path) -> str:
    mark = uuid.uuid4().hex
    body = (
        (
            f'--{mark}\r\nContent-Disposition: form-data; name="language"\r\n\r\nen\r\n'
            f'--{mark}\r\nContent-Disposition: form-data; name="file"; filename="{pdf.name}"\r\n'
            "Content-Type: application/pdf\r\n\r\n"
        ).encode()
        + pdf.read_bytes()
        + f"\r\n--{mark}--\r\n".encode()
    )
    head = {**USER, "Content-Type": f"multipart/form-data; boundary={mark}"}
    with urllib.request.urlopen(urllib.request.Request(f"{API}/books", body, head)) as r:
        reply = json.load(r)
    while (job := get(f"{API}/ingestion-jobs/{reply['job_id']}"))["status"] in (
        "queued",
        "running",
    ):
        time.sleep(2)
    print("book:", job["status"])
    return str(reply["book"]["id"])


def prompts(pdf: Path) -> None:
    have = [b["id"] for b in get(f"{API}/books") if b["title"] == pdf.stem]
    book = have[0] if have else upload(pdf)
    rows = json.loads((HERE / "questions.json").read_text(encoding="utf-8"))
    for row in rows:
        started, event, answer = time.monotonic(), "", ""
        with post(f"{API}/books/{book}/chat", {"question": row["q"]}, USER) as reply:
            for raw in reply:
                line = raw.decode().rstrip()
                if line.startswith("event:"):
                    event = line[6:].strip()
                elif line.startswith("data:"):
                    data = json.loads(line[5:])
                    if event == "citations":
                        row["citations"] = data
                    elif event == "token":
                        row.setdefault("app_first_s", round(time.monotonic() - started, 2))
                        answer += data["text"]
        row["app_total_s"] = round(time.monotonic() - started, 2)
        row["app_answer"] = answer
        row["title"] = pdf.stem
    # The app refused these before any model saw them; the model still gets a question to answer.
    by_id = {row["id"]: row for row in rows}
    for row in rows:
        row["refused_by_app"] = not row["citations"]
        if row["refused_by_app"]:
            row["citations"] = by_id[row["passages_from"]]["citations"]
    cmd = ["docker", "compose", "-p", "q287", "exec", "-T", "api", "python", "-c", IN_API]
    done = subprocess.run(cmd, input=json.dumps(rows).encode(), capture_output=True)
    if done.returncode:
        raise SystemExit(done.stderr.decode()[-2000:])
    rows = json.loads(done.stdout)
    for row in rows:
        text = " ".join(row["messages"][1]["content"].split()).lower()
        row["evidence_found"] = {e: e.lower() in text for e in row["evidence"]}
        print(row["id"], row["evidence_found"], "|", row["app_answer"][:150].replace("\n", " "))
    save(OUT / "prompts.json", rows)


def run(model: str, ctx: int, rounds: int, app_sampling: bool, tag: str) -> None:
    rows = json.loads((OUT / "prompts.json").read_text(encoding="utf-8"))
    own = next(v for k, v in SAMPLING.items() if model.startswith(k))
    sampling = APP_SAMPLING if app_sampling else own
    options = {**sampling, "num_ctx": ctx, "num_predict": 512}
    for loaded in json.load(urllib.request.urlopen(f"{OLLAMA}/api/ps"))["models"]:
        post(f"{OLLAMA}/api/generate", {"model": loaded["name"], "keep_alive": 0}).read()
    time.sleep(3)
    report: dict[str, Any] = {
        "model": model,
        "date": datetime.datetime.now().isoformat(timespec="seconds"),
        "options": options,
        "machine": platform.node(),
        "processor": platform.processor(),
        "gpu": smi("name,driver_version,power.limit"),
        "gpu_clock_max_mhz": int(smi("clocks.max.gr")),
        "gpu_memory_before_mib": int(smi("memory.used")),
        "answers": [],
    }
    card = CardLog()
    for row, seed in [(row, 287 + n) for n in range(rounds) for row in rows]:
        started = time.monotonic()
        post(f"{OLLAMA}/api/embed", {"model": "bge-m3", "input": [row["q"]]}).read()
        embedded = time.monotonic() - started
        payload = {"model": model, "messages": row["messages"]}
        payload["options"] = {**options, "seed": seed}
        if model.startswith(("qwen3.5", "gemma4")):
            payload["think"] = False
        first, answer, last = 0.0, "", {}
        with post(f"{OLLAMA}/api/chat", payload) as reply:
            for raw in reply:
                last = json.loads(raw)
                piece = last["message"].get("content", "")
                if piece and not first:
                    first = time.monotonic() - started
                answer += piece
        ended = time.monotonic()
        report["answers"].append(
            {
                "id": row["id"],
                "seed": seed,
                "embed_s": round(embedded, 2),
                "first_s": round(first, 2),
                "total_s": round(ended - started, 2),
                "load_s": round(last.get("load_duration", 0) / 1e9, 2),
                "prompt_tokens": last.get("prompt_eval_count"),
                "answer_tokens": last.get("eval_count"),
                "tokens_per_s": round(last["eval_count"] / (last["eval_duration"] / 1e9), 1),
                "stopped": last.get("done_reason"),
                "gpu_memory_mib": int(smi("memory.used")),
                "card": card.between(started, ended),
                "answer": answer,
            }
        )
    card.process.terminate()
    report["loaded_at_end"] = [
        {k: m.get(k) for k in ("name", "size", "size_vram", "context_length")}
        for m in json.load(urllib.request.urlopen(f"{OLLAMA}/api/ps"))["models"]
    ]
    name = f"{model.replace(':', '-')}-ctx{ctx}-x{rounds}"
    name += "-app-sampling" * app_sampling + (f"-{tag}" if tag else "")
    save(OUT / f"{name}.json", report)
    warm = sorted(a["first_s"] for a in report["answers"][1:])
    total = sorted(a["total_s"] for a in report["answers"][1:])
    print(
        f"== {model}: first word {warm[len(warm) // 2]} s (slowest {warm[-1]}), whole answer "
        f"{total[len(total) // 2]} (slowest {total[-1]}), cold {report['answers'][0]['first_s']}"
    )
    print(
        "   memory",
        report["gpu_memory_before_mib"],
        "->",
        max(a["gpu_memory_mib"] for a in report["answers"]),
        "MiB;",
        report["loaded_at_end"],
    )
    for a in report["answers"]:
        print("  ", a["id"], a["first_s"], a["total_s"], a["tokens_per_s"], a["card"])
        print(f"   {a['id']}: {a['answer'][:230]!r}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="step", required=True)
    sub.add_parser("prompts").add_argument("pdf", type=Path)
    one = sub.add_parser("run")
    one.add_argument("model")
    one.add_argument("--ctx", type=int, default=8192)
    one.add_argument("--rounds", type=int, default=1)
    one.add_argument("--app-sampling", action="store_true")
    one.add_argument("--tag", default="")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]  # Vietnamese answers
    if args.step == "prompts":
        prompts(args.pdf)
    else:
        run(args.model, args.ctx, args.rounds, args.app_sampling, args.tag)
