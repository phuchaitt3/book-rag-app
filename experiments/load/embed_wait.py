"""How long a question waits at the embedding server while a book is being uploaded (#515, step 1).

  uv run --frozen python experiments/load/embed_wait.py --url http://127.0.0.1:11434 --out x.json

An upload is imitated by loops that send one request of N chunks after another. Meanwhile single
questions arrive at random moments, whatever the server does. Rules: docs/benchmarks/
uploads-and-questions.md. Every step is written to <out> as it ends.
"""

import argparse
import asyncio
import json
import random
import subprocess
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
from embed_api import embed as ask
from setup_data import TOPICS, make_pdf
from worker_bench import hardware

from book_rag.chunking import chunk_book
from book_rag.parsing import parse_pdf

MODEL = "bge-m3"
RATE = 1.0  # questions a second


def pct(values: list[float], q: float) -> float | None:
    ordered = sorted(values)
    return round(ordered[min(len(ordered) - 1, int(q * len(ordered)))], 3) if ordered else None


async def step(
    url: str,
    texts: list[str],
    size: int,
    loops: int,
    seconds: float,
    kind: str = "ollama",
    model: str = MODEL,
    upload_url: str | None = None,
) -> dict[str, Any]:
    """`size` chunks per request, `loops` uploads at once; size 0 is questions alone.

    `upload_url` is a second server for the uploads (#579); without it they share `url`.
    """
    waits: list[float] = []
    late: list[float] = []
    uploaded: list[tuple[int, float]] = []  # chunks, and when the last one was done
    rng = random.Random(f"{size}-{loops}")
    async with httpx.AsyncClient(timeout=120) as client:

        async def upload(who: int) -> None:
            sent = 0
            while time.perf_counter() < end:
                # A new first line per text, so that no cached result can answer it.
                body = [
                    f"{size}-{loops}-{who}-{sent + i} {texts[(sent + i) % len(texts)]}"
                    for i in range(size)
                ]
                await ask(client, upload_url or url, kind, model, body)
                sent += size
            uploaded.append((sent, time.perf_counter() - begin))  # the last request in full

        async def question(planned: float) -> None:
            late.append(time.perf_counter() - planned)
            number = rng.randrange(1_000_000)
            text = f"Người dân vùng {rng.choice(TOPICS)} sống bằng nghề gì, số {number}?"
            await ask(client, url, kind, model, [text])
            waits.append(time.perf_counter() - planned)

        begin = time.perf_counter()
        end = begin + seconds
        uploads = [asyncio.create_task(upload(i)) for i in range(loops if size else 0)]
        questions = []
        planned = begin + rng.expovariate(RATE)
        while planned < end:
            await asyncio.sleep(max(0.0, planned - time.perf_counter()))
            questions.append(asyncio.create_task(question(planned)))
            planned += rng.expovariate(RATE)
        await asyncio.gather(*uploads, *questions)
    return {
        "chunks_per_request": size,
        "uploads_at_once": loops if size else 0,
        "questions": len(waits),
        "wait_p50_s": pct(waits, 0.5),
        "wait_p95_s": pct(waits, 0.95),
        "wait_max_s": pct(waits, 1.0),
        # All uploads share one server, so all their chunks over the time until the last ended.
        "chunks_per_s": round(sum(n for n, _ in uploaded) / max(t for _, t in uploaded), 2)
        if uploaded
        else 0,
        "sent_late_p95_s": pct(late, 0.95),
        "waits_s": [round(w, 3) for w in waits],  # to pool the rounds of one option
    }


def on_mains() -> bool:
    ask = "(Get-CimInstance -Namespace root/wmi BatteryStatus).PowerOnline"
    out = subprocess.check_output(["powershell", "-NoProfile", "-Command", ask], text=True)
    return "True" in out


def laptop_state() -> dict[str, str]:
    """The hardware and power settings in force, read live.

    Refuses to run on battery: the graphics card then keeps its memory at 810 MHz (seen
    2026-12-25), so the result would describe the power saving and not the server.
    """
    if not on_mains():
        raise SystemExit("on battery: plug the laptop in first")
    gpu = ["nvidia-smi", "--query-gpu=name,clocks.max.sm,clocks.sm", "--format=csv,noheader"]
    cap = ["python", str(Path.home() / "claude-config/scripts/gpu_run.py"), "cap", "status"]
    turbo = ["powercfg", "/query", "SCHEME_CURRENT", "SUB_PROCESSOR", "PROCTHROTTLEMAX"]
    lines = subprocess.check_output(turbo, text=True).splitlines()
    percent = [x.split(":")[1].strip() for x in lines if "AC Power Setting Index" in x]
    info = {k: v for k, v in hardware().items() if k != "worker_limit"}  # no worker here
    return (
        info
        | {"mains_power": "yes", "cpu_max_percent_hex": percent[0] if percent else "unknown"}
        | {"gpu": subprocess.check_output(gpu, text=True).strip()}
        | {"gpu_cap": subprocess.run(cap, capture_output=True, text=True).stdout.strip()}
    )


def setup(url: str) -> dict[str, Any]:
    state = laptop_state()
    loaded = httpx.get(f"{url}/api/ps").json()["models"]
    return {
        "started": datetime.now().isoformat(timespec="seconds"),
        "hardware": state,
        "ollama": httpx.get(f"{url}/api/version").json()["version"],
        "on_gpu": [m["size_vram"] == m["size"] for m in loaded],
    }


async def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--url", required=True)
    p.add_argument("--sizes", default="0,32,8,4,2,1")
    p.add_argument("--seconds", type=float, default=60)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    texts = [c.text for c in chunk_book(parse_pdf(make_pdf(50, seed=999), title="u"))]
    await step(a.url, texts, 1, 1, 3)  # loads the model; not reported
    result: dict[str, Any] = await asyncio.to_thread(setup, a.url) | {
        "chunk_chars_mean": round(sum(map(len, texts)) / len(texts)),
        "seconds_per_step": a.seconds,
        "rows": [],
    }

    async def run(size: int, loops: int) -> dict[str, Any]:
        row = await step(a.url, texts, size, loops, a.seconds)
        result["rows"].append(row)
        a.out.write_text(json.dumps(result, indent=1))
        print(json.dumps(row), flush=True)
        return row

    rows = {size: await run(size, 1) for size in map(int, a.sizes.split(","))}
    # The rule fixed before the run: at most 0.7 s of waiting, at most 25% fewer chunks a second.
    fit = [
        s
        for s, row in rows.items()
        if 0 < s < 32
        and row["wait_p95_s"] <= 0.7
        and row["chunks_per_s"] >= 0.75 * rows[32]["chunks_per_s"]
    ]
    result["fits_the_rule"] = fit
    await run(32, 4)
    if fit:
        await run(max(fit), 4)
    a.out.write_text(json.dumps(result, indent=1))
    print("sizes within the rule:", fit)


if __name__ == "__main__":
    asyncio.run(main())
