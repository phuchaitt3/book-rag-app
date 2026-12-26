"""Compares ways to embed text while several books are uploaded (#579).

  uv run --frozen python experiments/load/embed_servers.py prepare
  uv run --frozen python experiments/load/embed_servers.py screen
  uv run --frozen python experiments/load/embed_servers.py round --number 1
  uv run --frozen python experiments/load/embed_servers.py judge

Plan and rule: docs/benchmarks/embedding-servers.md. Run `screen` and `round` under the GPU lock.
Each option's containers are started new and removed after it. Every step is written as it ends.
--smoke makes steps of 3 s, runs on any machine and writes to a file of its own.
"""

import argparse
import asyncio
import json
import os
import statistics
import subprocess
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
from embed_api import embed
from embed_wait import laptop_state, pct, step
from setup_data import make_pdf

from book_rag.chunking import chunk_book
from book_rag.parsing import parse_pdf

HERE = Path(__file__).parent
RESULTS = HERE / "results" / "embed-servers"
WAIT_LIMIT, RATE_TARGET = 0.7, 4.4  # seconds (p95), chunks per second
FORMATS = ("f16", "f32", "q8")
SIZES = (1, 2, 4, 8)
UPLOADS = 4
MAX_TRIES = 4  # a disturbed step is repeated at most three times
ORDERS = {
    1: "A A2 C B1 B2",
    2: "B2 B1 C A2 A",
    3: "C B2 A B1 A2",
    4: "A2 A B2 C B1",
    5: "B1 C A2 B2 A",
}


@dataclass
class Option:
    profile: str
    kind: str
    port: int
    model: str = ""
    size: int = 1
    upload_port: int | None = None
    env: dict[str, str] = field(default_factory=dict)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    @property
    def upload_url(self) -> str | None:
        return f"http://127.0.0.1:{self.upload_port}" if self.upload_port else None


def options(picks: dict[str, Any]) -> dict[str, Option]:
    fastest = f"bge-m3-{picks['ollama_format']}"
    llama = {"LLAMA_FORMAT": picks["llama_format"]}
    return {
        "A": Option("ollama", "ollama", 18434, "bge-m3-f16"),
        "A2": Option("ollama", "ollama", 18434, fastest),
        "C": Option("two-ollamas", "ollama", 18434, fastest, upload_port=18435),
        "B1": Option("llamacpp", "llamacpp", 18436, size=picks["llama_size"], env=llama),
        "B2": Option("tei", "tei", 18437, size=picks["tei_size"]),
    }


def compose(option: Option, *command: str) -> None:
    args = [
        "docker",
        "compose",
        "-f",
        str(HERE / "compose.embed.yaml"),
        "--profile",
        option.profile,
    ]
    subprocess.run([*args, *command], check=True, env=os.environ | option.env, capture_output=True)


def gpu_reading() -> tuple[float, float, float]:
    fields = "utilization.gpu,power.draw,memory.used"
    ask = ["nvidia-smi", f"--query-gpu={fields}", "--format=csv,noheader,nounits"]
    busy, watts, memory = subprocess.check_output(ask, text=True).split(",")
    return float(busy), float(watts), float(memory)


class Bench:
    def __init__(self, out: Path, smoke: bool) -> None:
        self.out, self.smoke = out, smoke
        # The synthetic text of #515, so that option A can be compared with its figures.
        self.texts = [c.text for c in chunk_book(parse_pdf(make_pdf(50, seed=999), title="u"))]
        self.result: dict[str, Any] = {
            "started": datetime.now().isoformat(timespec="seconds"),
            "hardware": {"smoke": "yes"} if smoke else laptop_state(),
            "rows": [],
        }

    def save(self) -> None:
        self.out.parent.mkdir(parents=True, exist_ok=True)
        self.out.write_text(json.dumps(self.result, indent=1) + "\n")

    async def wait_ready(self, option: Option) -> None:
        """Loads the model on every server of the option and runs it for a few seconds."""
        limit = time.monotonic() + 600  # the first start of TEI downloads the model
        async with httpx.AsyncClient(timeout=300) as client:
            for url in filter(None, (option.url, option.upload_url)):
                while True:
                    try:
                        await embed(client, url, option.kind, option.model, ["xin chào"])
                        break
                    except httpx.HTTPError:
                        if time.monotonic() > limit:
                            raise
                        await asyncio.sleep(1)
                for i in range(1 if self.smoke else 10):
                    await embed(client, url, option.kind, option.model, [f"{i} {self.texts[i]}"])

    async def run(self, name: str, option: Option, size: int, loops: int, seconds: float) -> Any:
        for _ in range(MAX_TRIES):
            readings: list[tuple[float, float, float]] = []

            async def sample(into: list[tuple[float, float, float]]) -> None:
                while True:
                    into.append(await asyncio.to_thread(gpu_reading))
                    await asyncio.sleep(3)

            sampler = asyncio.create_task(sample(readings))
            try:
                row = await step(
                    option.url,
                    self.texts,
                    size,
                    loops,
                    3 if self.smoke else seconds,
                    option.kind,
                    option.model,
                    option.upload_url,
                )
            finally:
                sampler.cancel()
            busy, watts, memory = (round(statistics.median(x)) for x in zip(*readings, strict=True))
            row = {
                "option": name,
                "model": option.model or option.env.get("LLAMA_FORMAT", "f32"),
            } | row
            row |= {"gpu_busy_percent": busy, "gpu_watts": watts, "gpu_memory_mb": memory}
            row["disturbed"] = (row["sent_late_p95_s"] or 0) > 0.1
            self.result["rows"].append(row)
            self.save()
            print(json.dumps({k: v for k, v in row.items() if k != "waits_s"}), flush=True)
            if not row["disturbed"]:
                return row
        raise SystemExit("disturbed four times: something else uses this machine")

    async def with_servers(self, option: Option, steps: Any) -> None:
        compose(option, "up", "-d")
        try:
            await self.wait_ready(option)
            await steps()
        finally:
            compose(option, "down")


def pick_size(rows: list[dict[str, Any]]) -> int:
    """The fastest size within the wait limit; if none is, the one with the shortest wait."""
    fit = [r for r in rows if r["wait_p95_s"] <= WAIT_LIMIT]
    if fit:
        return int(max(fit, key=lambda r: r["chunks_per_s"])["chunks_per_request"])
    return int(min(rows, key=lambda r: r["wait_p95_s"])["chunks_per_request"])


async def screen(bench: Bench) -> None:
    rates: dict[str, dict[str, float]] = {"ollama": {}, "llama": {}}
    for f in FORMATS:
        ollama = Option("ollama", "ollama", 18434, f"bge-m3-{f}")
        llama = Option("llamacpp", "llamacpp", 18436, env={"LLAMA_FORMAT": f})
        for name, option in (("ollama", ollama), ("llama", llama)):

            async def one(name: str = name, option: Option = option, f: str = f) -> None:
                row = await bench.run(f"screen-{name}", option, 1, 1, 20)
                rates[name][f] = row["chunks_per_s"]

            await bench.with_servers(option, one)
    picks: dict[str, Any] = {f"{n}_format": max(r, key=lambda f: r[f]) for n, r in rates.items()}
    batching = {
        "llama": Option("llamacpp", "llamacpp", 18436, env={"LLAMA_FORMAT": picks["llama_format"]}),
        "tei": Option("tei", "tei", 18437),
    }
    for name, option in batching.items():

        async def sizes(name: str = name, option: Option = option) -> None:
            rows = [await bench.run(f"screen-{name}", option, s, UPLOADS, 20) for s in SIZES]
            picks[f"{name}_size"] = pick_size(rows)

        await bench.with_servers(option, sizes)
    bench.result["picks"] = picks
    bench.save()
    print("picks:", picks)


async def one_round(bench: Bench, number: int, names: list[str], picks: dict[str, Any]) -> None:
    known = options(picks)
    for name in names:
        option = known[name]

        async def steps(name: str = name, option: Option = option) -> None:
            await bench.run(name, option, option.size, UPLOADS, 60)
            if number == 1:
                await bench.run(name, option, option.size, 1, 30)

        await bench.with_servers(option, steps)


def judge(rounds: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Each option against the two speed targets, over all its undisturbed rounds."""
    by_option: dict[str, list[dict[str, Any]]] = {}
    for r in rounds:
        for row in r["rows"]:
            if row["uploads_at_once"] == UPLOADS and not row["disturbed"]:
                by_option.setdefault(row["option"], []).append(row)
    verdicts: dict[str, dict[str, Any]] = {}
    for name, rows in sorted(by_option.items()):
        waits = [w for row in rows for w in row["waits_s"]]
        p95 = pct(waits, 0.95) or 0.0
        rate = statistics.median(row["chunks_per_s"] for row in rows)
        verdicts[name] = {
            "rounds": len(rows),
            "questions": len(waits),
            "wait_p50_s": pct(waits, 0.5),
            "wait_p95_s": p95,
            "wait_p95_by_round": [row["wait_p95_s"] for row in rows],
            "chunks_per_s": rate,
            "chunks_per_s_by_round": [row["chunks_per_s"] for row in rows],
            "questions_target": p95 <= WAIT_LIMIT,
            "uploads_target": rate >= RATE_TARGET,
            "far_off": p95 > 2 * WAIT_LIMIT or rate < RATE_TARGET / 2,
            "rounds_disagree": len({row["wait_p95_s"] <= WAIT_LIMIT for row in rows}) > 1
            or len({row["chunks_per_s"] >= RATE_TARGET for row in rows}) > 1,
        }
    return verdicts


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("command", choices=["prepare", "screen", "round", "judge"])
    p.add_argument("--number", type=int, choices=sorted(ORDERS), default=1)
    p.add_argument("--only", help="options of this round, for example 'A2 B1'")
    p.add_argument("--smoke", action="store_true")
    a = p.parse_args()
    folder = HERE / ".data" / "smoke" if a.smoke else RESULTS
    if a.command == "prepare":
        subprocess.run(
            ["docker", "compose", "-f", str(HERE / "compose.embed.yaml"), "run", "--rm", "prepare"],
            check=True,
        )
    elif a.command == "screen":
        asyncio.run(screen(Bench(folder / "screen.json", a.smoke)))
    elif a.command == "round":
        picks = json.loads((folder / "screen.json").read_text())["picks"]
        wanted = (a.only or ORDERS[a.number]).split()
        names = [n for n in ORDERS[a.number].split() if n in wanted]
        bench = Bench(folder / f"round-{a.number}.json", a.smoke)
        asyncio.run(one_round(bench, a.number, names, picks))
    else:
        files = sorted(folder.glob("round-*.json"))
        print(json.dumps(judge([json.loads(f.read_text()) for f in files]), indent=1))


if __name__ == "__main__":
    main()
