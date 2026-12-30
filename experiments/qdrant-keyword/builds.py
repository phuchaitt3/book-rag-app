"""Is the static build of Qdrant 1.21.0 slower at keyword search than the image the app ships?
Plan and rule: PREREG-645.md, "Both builds on one machine".

    uv run python builds.py DIR OUT.json --static PATH [--others] [--smoke]

DIR is filled by `split.py data`. PATH is the static release binary. It runs inside the shipped
image, in place of the image's own binary, so that only the build differs. Every block is written to
OUT.json as it ends. `--others` is the second test, "The other differences".
"""

import argparse
import asyncio
import json
import platform
import random
import re
import subprocess
import time
import urllib.request
from pathlib import Path
from statistics import median

from qdrant_client import models
from split import Bench, Library, docker, same, say

NAME, VOLUME = "kw645-builds", "kw645-builds"
HTTP, GRPC = 6433, 6434
COLLECTION = "one"
# Who serves the searches, in order, on the chunks that each build filled.
VISITS = {
    "image": ["image", "static", "static", "image", "image", "static"],
    "static": ["static", "image", "image", "static", "static", "image"],
}
# The second test: the collection settings of the Kaggle runs, then the same without the links.
OTHERS = {"links": ["static", "image"] * 3, "no links": ["static", "image"] * 3}
SLOW, NOT_SLOW = 28.0, 14.0  # ms of processor time per case C search


def shipped_image() -> str:
    compose = (Path(__file__).parents[2] / "compose.yaml").read_text(encoding="utf-8")
    return re.search(r"image: (qdrant/qdrant:\S+)", compose)[1]


def stop() -> None:
    subprocess.run(["docker", "rm", "-f", NAME], capture_output=True, check=False)


def empty() -> None:
    stop()
    docker("volume", "rm", "-f", VOLUME)


def start(build: str, static: Path) -> str:
    """Start one build on the volume, wait until it is ready, return the checksum of its binary."""
    stop()
    swap = ["-v", f"{static.resolve()}:/qdrant/qdrant:ro"] if build == "static" else []
    docker(
        "run", "-d", "--name", NAME, "-e", "QDRANT__TELEMETRY_DISABLED=true",
        "-p", f"127.0.0.1:{HTTP}:6333", "-p", f"127.0.0.1:{GRPC}:6334",
        "-v", f"{VOLUME}:/qdrant/storage", *swap, shipped_image(),
    )  # fmt: skip
    for _ in range(600):
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{HTTP}/readyz", timeout=2) as r:
                if r.status == 200:
                    return docker("exec", NAME, "sha256sum", "/qdrant/qdrant").split()[0]
        except OSError:
            time.sleep(0.2)
    raise RuntimeError("Qdrant was not ready: " + docker("logs", "--tail", "30", NAME))


def cpu_model() -> str:
    found = re.search(r"model name\s*: (.+)", Path("/proc/cpuinfo").read_text())
    return found[1] if found else platform.processor()


def like_kaggle(b: Bench, links: bool) -> None:
    b.size = 1024
    b.hnsw = models.HnswConfigDiff(m=16, ef_construct=64, full_scan_threshold=500)
    b.words_index = b.words_index.model_copy(update={"enable_hnsw": links})


def verdict(blocks: list[dict]) -> dict:
    """The rule of the plan, for each fill alone; both must agree."""
    out: dict = {}
    for filled in dict.fromkeys(b["filled_by"] for b in blocks):
        cost = {}
        for build in ("image", "static"):
            rows = [
                b["cpu_ms"] for b in blocks
                if (b["filled_by"], b["build"], b["case"]) == (filled, build, "C")
            ]  # fmt: skip
            if max(rows) > 2 * min(rows):
                cost[build] = "unsteady"
            else:
                m = median(rows)
                cost[build] = "slow" if m >= SLOW else "not slow" if m <= NOT_SLOW else "between"
        out[filled] = cost
    return out


async def run(args: argparse.Namespace) -> None:
    scale, n = (10, 10) if args.smoke else (1, 200)
    lib = Library(args.folder, scale)
    say("library ready:", len(lib.words), "chunks")
    out: dict = {
        "smoke": args.smoke,
        "machine": {
            "name": "GitHub-hosted runner",
            "processor": cpu_model(),
            "docker": docker("info", "--format", "{{.NCPU}} processors, {{.MemTotal}} bytes"),
            "container_limits": "none",
        },
        "image": shipped_image(), "chunks": len(lib.words), "fills": {}, "blocks": [],
    }  # fmt: skip

    def save() -> None:
        args.out.write_text(json.dumps(out, indent=1), encoding="utf-8")

    def specs(case: str, seed: int, count: int) -> list:
        rng, rows = random.Random(seed), []
        for _ in range(count):
            books = lib.mid if case == "C" else rng.sample(lib.small, 10)
            rows.append((books, lib.question(books, rng)))
        return rows

    timed = {case: specs(case, i, n) for i, case in enumerate("CB", 1)}
    warm = {case: specs(case, 90 + i, n // 2) for i, case in enumerate("CB")}
    port = argparse.Namespace(container=NAME, http=HTTP, grpc=GRPC)
    first: dict[tuple[str, str], list] = {}
    for filler, visits in (OTHERS if args.others else VISITS).items():
        found = set(verdict(out["blocks"]).get("links", {}).values())
        if filler == "no links" and found == {"not slow"} and not args.smoke:
            break  # nothing to take apart
        empty()
        start("static" if args.others else filler, args.static)
        b = Bench(port, lib, 0)
        if args.others:
            like_kaggle(b, filler == "links")
        out["fills"][filler] = await b.fill(COLLECTION, 1)
        say("filled by", filler, out["fills"][filler])
        await b.client.close()
        save()
        for visit, build in enumerate(visits, 1):
            checksum = start(build, args.static)
            b = Bench(port, lib, 0)
            for case in "CB":
                await b.block(COLLECTION, "today", warm[case])
            for case in "CB":
                row, found = await b.block(COLLECTION, "today", timed[case])
                before = first.setdefault((filler, case), found)
                equal = sum(same(x, y) for x, y in zip(before, found, strict=True))
                row = {
                    "filled_by": filler, "visit": visit, "build": build, "case": case,
                    "binary": checksum[:12], "same_answers": equal,
                } | row  # fmt: skip
                out["blocks"].append(row)
                say(row)
                save()
            out["fills"][filler]["segments_after"] = b.segments(COLLECTION)
            await b.client.close()
    empty()
    out["verdict"] = verdict(out["blocks"])
    out["finished"] = True
    save()
    say(out["verdict"])


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("folder", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--static", type=Path, required=True, help="the static release binary")
    p.add_argument("--others", action="store_true", help="the second test")
    p.add_argument("--smoke", action="store_true", help="20,000 chunks, 10 searches a block")
    asyncio.run(run(p.parse_args()))
