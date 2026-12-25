"""Sends questions and records what became of each (#408; criteria: docs/benchmarks/load-test.md).

Runs inside the stack, started by answers.sh. Three kinds of step:
  capacity  --in-flight N   N questions always in flight, for --seconds and at least --at-least
  overload  --rate R        R questions a second at random moments, whatever the answers do
  burst     --rate R --burst B --every S   the same, plus three bursts of B questions at one moment
Writes <out>.jsonl (one line per question, as it ends) and <out>.json (the summary).
"""

import argparse
import asyncio
import json
import random
import socket
import time
import uuid
from collections import Counter
from pathlib import Path
from typing import Any

import httpx

API = "http://lb:8080"
GIVE_UP_S = 60.0
USEFUL_FIRST_WORD_S = 15.0
TOPICS = ["sông", "núi", "lúa", "triều đình", "thương mại", "làng xã", "đê điều", "chữ Nôm"]
BOOKS = json.loads((Path(__file__).parent / ".data" / "books.json").read_text())


def pct(values: list[float], q: float) -> float | None:
    ordered = sorted(values)
    return round(ordered[min(len(ordered) - 1, int(q * len(ordered)))], 3) if ordered else None


def api_hosts() -> list[str]:
    """Both API containers, asked directly: the load balancer would pick one."""
    found = socket.getaddrinfo("api", 8080, socket.AF_INET, socket.SOCK_STREAM)
    hosts = sorted({str(a[4][0]) for a in found})
    assert len(hosts) == 2, hosts
    return hosts


class Step:
    def __init__(self, client: httpx.AsyncClient, out: Path, questions: str) -> None:
        self.client = client
        # Its own questions in every step: Ollama keeps old prompts and skips the work of a repeat.
        self.rng = random.Random(questions)
        self.rows: list[dict[str, Any]] = []
        self.file = out.with_suffix(".jsonl").open("w", encoding="utf-8")
        self.start = time.perf_counter()
        self.in_progress: list[int] = []

    async def ask(self, planned: float, group: str) -> None:
        topic, number = self.rng.choice(TOPICS), self.rng.randrange(1_000_000)
        question = f"Người dân vùng {topic} sống bằng nghề gì, theo ghi chép số {number}?"
        url = f"{API}/books/{self.rng.choice(BOOKS)}/chat"
        sent = time.perf_counter() - self.start
        row: dict[str, Any] = {"planned": planned, "sent": sent, "group": group, "words": 0}
        row["id"] = uuid.uuid4().hex  # the API copies keep their stage times under it (loadapp.py)
        outcome = "cut_off"  # the stream ended with neither `done` nor `error`
        event = ""
        try:
            async with (
                asyncio.timeout(GIVE_UP_S),
                self.client.stream(
                    "POST",
                    url,
                    json={"question": question, "top_k": 6},
                    headers={"X-Question-Id": row["id"]},
                ) as r,
            ):
                row["status"] = r.status_code
                if r.status_code != 200:
                    body = (await r.aread()).decode()
                    row["retry_after"] = r.headers.get("retry-after")
                    # Only a refusal by the limit carries Retry-After; other 503s are failures.
                    refused = r.status_code == 503 and row["retry_after"] is not None
                    outcome = "refused" if refused else "failed"
                    row["detail"] = body[:200]
                else:
                    async for line in r.aiter_lines():
                        if line.startswith("event:"):
                            event = line[6:].strip()
                            if event == "citations":
                                row["passages"] = time.perf_counter() - self.start - planned
                            elif event == "token":
                                row["words"] += 1
                                row.setdefault("first", time.perf_counter() - self.start - planned)
                            elif event in ("done", "error"):
                                outcome = event
        except TimeoutError:
            outcome = "given_up"
        except httpx.HTTPError as error:
            outcome, row["detail"] = "failed", repr(error)[:200]
        row["outcome"] = outcome
        row["total"] = time.perf_counter() - self.start - planned
        self.rows.append(row)
        self.file.write(json.dumps(row, ensure_ascii=False) + "\n")
        self.file.flush()

    async def watch(self) -> None:
        """Both containers' answers in progress, read together every 0.25 s."""
        hosts = api_hosts()
        while True:
            try:
                replies = await asyncio.gather(
                    *(self.client.get(f"http://{h}:8080/in-progress", timeout=5) for h in hosts)
                )
                self.in_progress.append(sum(int(r.text) for r in replies))
            except httpx.HTTPError:
                self.in_progress.append(-1)  # unread, counted in the summary
            await asyncio.sleep(0.25)


def new_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        headers={"X-Dev-User": "load-user"},
        timeout=httpx.Timeout(GIVE_UP_S + 5),
        limits=httpx.Limits(max_connections=None, max_keepalive_connections=20),
    )


async def warm_up(client: httpx.AsyncClient, out: Path, questions: str) -> None:
    """Both models loaded and every container's connections open; not recorded. A cold model takes
    longer to load than the app waits for it, so repeat until four answers complete. One at a time,
    so that no limit refuses them."""
    for attempt in range(6):
        step = Step(client, out.with_name("warmup"), f"warmup-{questions}-{attempt}")
        for _ in range(4):
            await step.ask(0.0, "warmup")
        if all(r["outcome"] == "done" for r in step.rows):
            return
    raise SystemExit("warm-up: no complete answers after 6 tries")


async def capacity(step: Step, in_flight: int, seconds: float, at_least: int) -> None:
    async def one_after_another() -> None:
        while True:
            now = time.perf_counter() - step.start
            if now >= seconds and len(step.rows) >= at_least:
                return
            await step.ask(now, "steady")

    await asyncio.gather(*(one_after_another() for _ in range(in_flight)))


async def on_schedule(step: Step, plan: list[tuple[float, str]]) -> None:
    tasks = []
    for planned, group in sorted(plan):
        await asyncio.sleep(max(0.0, planned - (time.perf_counter() - step.start)))
        tasks.append(asyncio.create_task(step.ask(planned, group)))
    await asyncio.gather(*tasks)


def random_moments(rng: random.Random, rate: float, seconds: float) -> list[tuple[float, str]]:
    moments, t = [], rng.expovariate(rate)
    while t < seconds:
        moments.append((t, "steady"))
        t += rng.expovariate(rate)
    return moments


def summarise(rows: list[dict[str, Any]], elapsed: float) -> dict[str, Any]:
    outcomes = Counter(r["outcome"] for r in rows)
    first = [r["first"] for r in rows if "first" in r]
    refused = [r for r in rows if r["outcome"] == "refused"]
    done = [r for r in rows if r["outcome"] == "done"]
    useful = [r for r in done if r.get("first", GIVE_UP_S) <= USEFUL_FIRST_WORD_S]
    late = [r["sent"] - r["planned"] for r in rows]
    return {
        "questions": len(rows),
        "outcomes": dict(outcomes),
        "answers_per_s": round(len(done) / elapsed, 3),
        "useful_per_s": round(len(useful) / elapsed, 3),
        "first_word_p50": pct(first, 0.5),
        "first_word_p95": pct(first, 0.95),
        "first_word_max": pct(first, 1.0),
        "answer_total_p50": pct([r["total"] for r in done], 0.5),
        "words_p50": pct([r["words"] for r in done], 0.5),
        "refusal_p95": pct([r["total"] for r in refused], 0.95),
        "sent_late_p95": pct(late, 0.95),
    }


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("kind", choices=["capacity", "overload", "burst"])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--in-flight", type=int, default=1)
    parser.add_argument("--seconds", type=float, default=60)
    parser.add_argument("--at-least", type=int, default=40)
    parser.add_argument("--rate", type=float, default=1)
    parser.add_argument("--burst", type=int, default=0)
    parser.add_argument("--every", type=float, default=30)
    parser.add_argument("--seed", type=int, default=1, help="draws the moments, not the questions")
    parser.add_argument("--questions", required=True, help="any text; draws the questions")
    args = parser.parse_args()
    async with new_client() as client:
        await warm_up(client, args.out, args.questions)
        step = Step(client, args.out, args.questions)
        watcher = asyncio.create_task(step.watch())
        if args.kind == "capacity":
            await capacity(step, args.in_flight, args.seconds, args.at_least)
        else:
            seconds = 3 * args.every if args.kind == "burst" else args.seconds
            plan = random_moments(random.Random(args.seed), args.rate, seconds)
            if args.kind == "burst":
                moments = [args.every * i + 5 for i in range(3)]
                plan += [
                    (t, f"burst{i + 1}") for i, t in enumerate(moments) for _ in range(args.burst)
                ]
            await on_schedule(step, plan)
        elapsed = time.perf_counter() - step.start
        watcher.cancel()
    groups = {
        name: summarise([r for r in step.rows if r["group"].startswith(name)], elapsed)
        for name in ("steady", "burst")
    }
    read = [n for n in step.in_progress if n >= 0]
    summary = {
        "args": {k: str(v) for k, v in vars(args).items()},
        "elapsed_s": round(elapsed, 1),
        "all": summarise(step.rows, elapsed),
        **{name: g for name, g in groups.items() if g["questions"]},
        "refused_without_retry_after": sum(
            r.get("status") in (429, 503) and r["retry_after"] is None for r in step.rows
        ),
        "in_progress_max": max(read, default=None),
        "in_progress_highest": Counter(read).most_common()
        and sorted(Counter(read).items(), reverse=True)[:3],
        "in_progress_readings": len(read),
        "in_progress_unread": len(step.in_progress) - len(read),
    }
    args.out.with_suffix(".json").write_text(json.dumps(summary, indent=1, ensure_ascii=False))
    print(json.dumps(summary["all"], ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main())
