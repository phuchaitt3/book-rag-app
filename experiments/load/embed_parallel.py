"""How much an Ollama embedding server gains from requests in parallel (#467).

  uv run --frozen python experiments/load/embed_parallel.py --url <address> --out x.json

Each request embeds the 20 chunks of the load test's 10-page PDF, as one ingestion job does. For
each level it keeps that many requests in flight for SECONDS and counts the finished ones.
"""

import argparse
import asyncio
import json
import statistics
import subprocess
import time
from pathlib import Path

import httpx
from setup_data import make_pdf
from worker_bench import hardware

from book_rag.chunking import chunk_book
from book_rag.parsing import parse_pdf


async def level(
    url: str, model: str, texts: list[str], n: int, seconds: float
) -> dict[str, object]:
    took: list[float] = []
    async with httpx.AsyncClient(timeout=120) as client:

        async def client_loop(who: int) -> None:
            turn = 0
            while time.perf_counter() < end:
                turn += 1
                # A different first line per request, so no cached result can answer it.
                body = [f"{n}-{who}-{turn} {t}" for t in texts]
                start = time.perf_counter()
                r = await client.post(f"{url}/api/embed", json={"model": model, "input": body})
                r.raise_for_status()
                took.append(time.perf_counter() - start)

        begin = time.perf_counter()
        end = begin + seconds
        await asyncio.gather(*(client_loop(i) for i in range(n)))
        elapsed = time.perf_counter() - begin
    return {
        "parallel": n,
        "requests": len(took),
        "requests_per_s": round(len(took) / elapsed, 2),
        "request_s_median": round(statistics.median(took), 2),
    }


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--url", required=True)
    p.add_argument("--model", default="bge-m3")
    p.add_argument("--levels", default="1,2,4,8")
    p.add_argument("--seconds", type=float, default=12)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    texts = [c.text for c in chunk_book(parse_pdf(make_pdf(10, seed=999), title="u"))]
    asyncio.run(level(a.url, a.model, texts, 1, 3))  # loads the model; not reported
    levels = [int(x) for x in a.levels.split(",")]
    both_ways = levels + levels[::-1]
    rows = [asyncio.run(level(a.url, a.model, texts, n, a.seconds)) for n in both_ways]
    gpu = ["nvidia-smi", "--query-gpu=name,clocks.max.sm,clocks.sm", "--format=csv,noheader"]
    info = hardware() | {"gpu": subprocess.check_output(gpu, text=True).strip()}
    version = httpx.get(f"{a.url}/api/version").json()["version"]
    loaded = httpx.get(f"{a.url}/api/ps").json()["models"]
    result = {
        "hardware": info,
        "ollama": version,
        "model": a.model,
        "chunks_per_request": len(texts),
        "on_gpu": [m["size_vram"] == m["size"] for m in loaded],
        "rows": rows,
    }
    a.out.write_text(json.dumps(result, indent=1))
    print(json.dumps(result, indent=1))


if __name__ == "__main__":
    main()
