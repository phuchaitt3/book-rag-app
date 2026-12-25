"""Questions at random moments while a large book is uploaded (#515, step 2).

Runs inside the stack, started by uploads.sh. Criteria: docs/benchmarks/uploads-and-questions.md.
With --book it uploads the file, asks from the moment its embedding starts until it ends, and
deletes the book; without, it asks --at-least questions. Two arms with the same --seed get the same
moments and, through --questions, different questions.
Writes <out>.jsonl (one line per question, as it ends) and <out>.json (the summary).
"""

import argparse
import asyncio
import json
import random
import time
from collections import Counter
from collections.abc import AsyncIterator, Callable
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
from answer_load import API, Step, api_hosts, new_client, pct, summarise, warm_up


async def job(client: httpx.AsyncClient, job_id: str) -> dict[str, Any]:
    r = await client.get(f"{API}/ingestion-jobs/{job_id}")
    r.raise_for_status()
    found: dict[str, Any] = r.json()
    return found


async def moments(seed: int, rate: float, start: float) -> AsyncIterator[float]:
    rng, t = random.Random(seed), 0.0
    while True:
        t += rng.expovariate(rate)
        await asyncio.sleep(max(0.0, t - (time.perf_counter() - start)))
        yield t


async def ask_until(step: Step, seed: int, rate: float, over: Callable[[int], bool]) -> None:
    tasks: list[asyncio.Task[None]] = []
    async for planned in moments(seed, rate, step.start):
        if over(len(tasks)):
            break
        tasks.append(asyncio.create_task(step.ask(planned, "steady")))
    await asyncio.gather(*tasks)


def spread(values: list[float]) -> dict[str, float | None]:
    return {"p50": pct(values, 0.5), "p95": pct(values, 0.95), "max": pct(values, 1.0)}


async def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--questions", required=True, help="any text; draws the questions")
    p.add_argument("--seed", type=int, required=True, help="draws the moments")
    p.add_argument("--rate", type=float, default=0.2)
    p.add_argument("--at-least", type=int, default=70)
    p.add_argument("--book", type=Path)
    a = p.parse_args()
    upload: dict[str, Any] = {}
    async with new_client() as client:
        await warm_up(client, a.out, a.questions)
        if a.book:
            files = {"file": (a.book.name, a.book.read_bytes(), "application/pdf")}
            r = await client.post(f"{API}/books", files=files, data={"title": a.questions})
            r.raise_for_status()
            book_id, job_id = r.json()["book"]["id"], r.json()["job_id"]
            async with asyncio.timeout(180):
                while (upload := await job(client, job_id))["stage"] != "embed":
                    assert upload["status"] not in ("failed", "succeeded"), upload
                    await asyncio.sleep(0.25)
        step = Step(client, a.out, a.questions)
        ended: list[float] = []  # when the upload ended, on the clock of `planned`

        async def follow() -> None:
            nonlocal upload
            while upload["status"] not in ("succeeded", "failed"):
                await asyncio.sleep(1)
                upload = await job(client, job_id)
            ended.append(time.perf_counter() - step.start)

        watcher = asyncio.create_task(step.watch())
        follower = asyncio.create_task(follow()) if a.book else None
        await ask_until(
            step,
            a.seed,
            a.rate,
            (lambda n: follower.done()) if follower else (lambda n: n >= a.at_least),
        )
        elapsed = time.perf_counter() - step.start
        watcher.cancel()
        if follower:
            await follower
            (await client.delete(f"{API}/books/{book_id}")).raise_for_status()
        stages: dict[str, dict[str, float]] = {}
        for host in api_hosts():
            stages |= (await client.get(f"http://{host}:8080/question-stages")).json()
    rows = [r | stages.get(r["id"], {}) for r in step.rows]
    a.out.with_suffix(".jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8"
    )
    told = [r for r in rows if "first" in r and "passages" in r]
    read = [n for n in step.in_progress if n >= 0]
    summary: dict[str, Any] = {
        "args": {k: str(v) for k, v in vars(a).items()},
        "finished": datetime.now().isoformat(timespec="seconds"),
        "elapsed_s": round(elapsed, 1),
        "all": summarise(rows, elapsed),
        "enough_questions": len(rows) >= a.at_least,
        "embed_s": spread([r["embed"] for r in rows if "embed" in r]),
        "search_s": spread([r["search"] for r in rows if "search" in r]),
        "passages_to_first_word_s": spread([r["first"] - r["passages"] for r in told]),
        "without_stage_times": sum("embed" not in r for r in rows),
        "in_progress": sorted(Counter(read).items()),
        "in_progress_over_4_share": round(sum(n > 4 for n in read) / max(1, len(read)), 3),
        "in_progress_unread": len(step.in_progress) - len(read),
    }
    if a.book:
        times = [datetime.fromisoformat(upload[k]) for k in ("started_at", "finished_at")]
        summary["upload"] = {
            "status": upload["status"],
            "error": upload["error"],
            "chunks": upload["chunks_total"],
            "seconds": round((times[1] - times[0]).total_seconds(), 1),
            "embedding_seconds": round(ended[0], 1),
        }
    a.out.with_suffix(".json").write_text(json.dumps(summary, indent=1, ensure_ascii=False))
    print(json.dumps({k: summary[k] for k in ("all", "embed_s", "upload") if k in summary}))


if __name__ == "__main__":
    asyncio.run(main())
