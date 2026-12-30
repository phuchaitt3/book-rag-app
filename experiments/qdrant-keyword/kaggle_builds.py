"""Both builds of Qdrant on one Kaggle CPU machine, which has no Docker.
Plans and rules: PREREG-645.md, "Both builds on Kaggle's processor" and, for --image-only, "The
shipped image at 1 million chunks".

    python kaggle_builds.py DIR OUT.json --static PATH [--image-only] [--smoke]

DIR is filled by `split.py data`. The shipped image is downloaded from Docker Hub by its digest, and
its program runs with the image's own system libraries. Every block is written as it ends.
"""

import argparse
import asyncio
import hashlib
import io
import json
import os
import random
import re
import shutil
import subprocess
import tarfile
import time
import urllib.request
from pathlib import Path

from builds import cpu_model, like_kaggle, shipped_image, verdict
from split import Bench, Library, same, say

WORK = Path("/tmp/kw645")
IMAGE, STORAGE, LOG = WORK / "image", WORK / "storage", WORK / "qdrant.log"
HTTP, GRPC = 6333, 6334
COLLECTION = "one"
VISITS = ["static", "image"] * 3
# --image-only, ms per case C search: the limits of the plan.
FITS, FITS_ONE_PART = 50.0, 79.0
LIBRARIES = "usr/lib/x86_64-linux-gnu"


def get(url: str, **headers: str) -> bytes:
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=300) as r:
        return r.read()


def unpack_image() -> None:
    """The image's program, configuration and system libraries, each part checked by its digest."""
    shutil.rmtree(WORK, ignore_errors=True)
    WORK.mkdir(parents=True)
    name, digest = shipped_image().split("@")
    repo = name.split(":")[0]
    auth = "https://auth.docker.io/token?service=registry.docker.io&scope=repository:"
    token = json.loads(get(f"{auth}{repo}:pull"))["token"]

    def part(kind: str, digest: str, accept: str) -> bytes:
        url = f"https://registry-1.docker.io/v2/{repo}/{kind}/{digest}"
        # Not a header of the request object: it must not follow the redirect to the file store.
        request = urllib.request.Request(url, headers={"Accept": accept})
        request.add_unredirected_header("Authorization", f"Bearer {token}")
        with urllib.request.urlopen(request, timeout=300) as r:
            data = r.read()
        if "sha256:" + hashlib.sha256(data).hexdigest() != digest:
            raise SystemExit(f"{kind} {digest} does not match its checksum")
        return data

    oci = "application/vnd.oci.image"
    index = json.loads(part("manifests", digest, f"{oci}.index.v1+json"))
    (amd64,) = [m for m in index["manifests"] if m["platform"]["architecture"] == "amd64"]
    manifest = json.loads(part("manifests", amd64["digest"], f"{oci}.manifest.v1+json"))
    for layer in manifest["layers"]:
        with tarfile.open(fileobj=io.BytesIO(part("blobs", layer["digest"], "*/*"))) as tar:
            for member in tar:
                if member.name.lstrip("./").startswith((LIBRARIES + "/", "qdrant/")):
                    try:
                        tar.extract(member, IMAGE, filter="data")
                    except tarfile.FilterError as e:
                        say("left out:", e)


class Server:
    def __init__(self, static: Path) -> None:
        shipped = IMAGE / "qdrant" / "qdrant"
        libraries = IMAGE / LIBRARIES
        loader = str(libraries / "ld-linux-x86-64.so.2")
        self.programs = {"image": shipped, "static": static.resolve()}
        self.commands = {
            "image": [loader, "--library-path", str(libraries), str(shipped)],
            "static": [str(static.resolve())],
        }
        self.process: subprocess.Popen | None = None

    def start(self, build: str) -> str:
        """Restart with this build, wait until it is ready, return the checksum of its program."""
        self.stop()
        env = os.environ | {
            "RUN_MODE": "production", "TZ": "Etc/UTC",  # as the image sets them
            "QDRANT__STORAGE__STORAGE_PATH": str(STORAGE),
            "QDRANT__STORAGE__SNAPSHOTS_PATH": str(WORK / "snapshots"),
            "QDRANT__SERVICE__HOST": "127.0.0.1", "QDRANT__TELEMETRY_DISABLED": "true",
        }  # fmt: skip
        with LOG.open("a") as log:
            self.process = subprocess.Popen(
                self.commands[build], cwd=IMAGE / "qdrant", env=env, stdout=log, stderr=log
            )
        for _ in range(3000):
            if self.process.poll() is not None:
                break
            try:
                get(f"http://127.0.0.1:{HTTP}/readyz")
                return hashlib.sha256(self.programs[build].read_bytes()).hexdigest()
            except OSError:
                time.sleep(0.1)
        raise RuntimeError(f"the {build} build did not start:\n{LOG.read_text()[-3000:]}")

    def stop(self) -> None:
        if self.process is None:
            return
        self.process.terminate()
        try:
            self.process.wait(timeout=60)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        self.process = None


class ProcessBench(Bench):
    server: Server

    def cpu_ms(self) -> float:
        """Processor time of all threads of Qdrant, the ended ones too."""
        stat = Path(f"/proc/{self.server.process.pid}/stat").read_text().rpartition(")")[2].split()
        return (int(stat[11]) + int(stat[12])) * 1000 / os.sysconf("SC_CLK_TCK")


def problems(blocks: list[dict], fills: dict, chunks: int) -> list[str]:
    """What makes the run void, apart from unsteady turns, which `verdict` reports."""
    out = [f"different answers: {b}" for b in blocks if b["same_answers"] != b["searches"]]
    for name, fill in fills.items():
        for when in ("segments", "segments_after"):
            held = [s["chunks"] for s in fill[when] if not s["writable"]]
            if len([n for n in held if n]) != 1 or max(held) < 0.99 * chunks:
                out.append(f"{name}, {when}: not one finished part")
    return out


def verdict_image(blocks: list[dict]) -> str:
    """The rule for --image-only: all turns must give the same answer."""

    def answer(ms: float) -> str:
        return "fits" if ms <= FITS else "fits in one part" if ms <= FITS_ONE_PART else "too costly"

    answers = {answer(b["cpu_ms"]) for b in blocks}
    return answers.pop() if len(answers) == 1 else "unclear"


def memory_free_gb() -> float:
    found = re.search(r"MemAvailable:\s+(\d+)", Path("/proc/meminfo").read_text())
    return round(int(found[1]) / 1e6, 1)


def machine() -> dict:
    return {
        "name": "Kaggle CPU session",
        "processor": cpu_model(),
        "processors": os.cpu_count(),
        "lscpu": subprocess.run(["lscpu"], capture_output=True, text=True).stdout.splitlines(),
        "memory": Path("/proc/meminfo").read_text().splitlines()[0],
        "container_limits": "none set by this script",
    }


async def run(args: argparse.Namespace) -> None:
    scale, n = (10, 10) if args.smoke else (1, 200)
    unpack_image()
    server = ProcessBench.server = Server(args.static)
    visits, fillers, filled_with = VISITS, ("links", "no links"), "static"
    if args.image_only:
        visits, fillers, filled_with = ["image"] * 3, ("no links",), "image"
    for build in sorted(set(visits)):  # stop at once if one cannot run here
        say(build, "starts:", server.start(build)[:12], get(f"http://127.0.0.1:{HTTP}/").decode())
    lib = Library(args.folder, scale, count_words=False)
    say("library ready:", len(lib.words), "chunks,", memory_free_gb(), "GB free")
    out: dict = {
        "smoke": args.smoke,
        "machine": machine(),
        "image": shipped_image(), "chunks": len(lib.words), "fills": {}, "blocks": [],
    }  # fmt: skip

    def save() -> None:
        args.out.write_text(json.dumps(out, indent=1), encoding="utf-8")

    def specs(seed: int, count: int) -> list:
        rng = random.Random(seed)
        return [(lib.mid, lib.question(lib.mid, rng)) for _ in range(count)]

    timed, warm = specs(1, n), specs(90, n // 2)  # the seeds of builds.py
    port = argparse.Namespace(http=HTTP, grpc=GRPC)
    for filler in fillers:
        server.stop()
        shutil.rmtree(STORAGE, ignore_errors=True)
        server.start(filled_with)
        b = ProcessBench(port, lib, 0)
        like_kaggle(b, filler == "links")
        out["fills"][filler] = await b.fill(COLLECTION, 1)
        out["fills"][filler] |= {"filled_with": filled_with, "memory_free_gb": memory_free_gb()}
        say("filled:", filler, out["fills"][filler])
        await b.client.close()
        save()
        first: list | None = None
        for visit, build in enumerate(visits, 1):
            checksum = server.start(build)
            b = ProcessBench(port, lib, 0)
            await b.block(COLLECTION, "today", warm)
            row, found = await b.block(COLLECTION, "today", timed)
            first = first or found
            row = {
                "filled_by": filler, "visit": visit, "build": build, "case": "C",
                "binary": checksum[:12],
                "same_answers": sum(same(x, y) for x, y in zip(first, found, strict=True)),
            } | row  # fmt: skip
            out["blocks"].append(row)
            say(row)
            save()
            out["fills"][filler]["segments_after"] = b.segments(COLLECTION)
            await b.client.close()
    server.stop()
    out["verdict"] = (verdict_image if args.image_only else verdict)(out["blocks"])
    out["void"] = problems(out["blocks"], out["fills"], len(lib.words))
    out["finished"] = True
    save()
    say(out["verdict"], "void:", out["void"])


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("folder", type=Path)
    p.add_argument("out", type=Path)
    p.add_argument("--static", type=Path, required=True, help="the static release binary")
    p.add_argument("--image-only", action="store_true", help="the shipped image, links off")
    p.add_argument("--smoke", action="store_true", help="20,000 chunks, 10 searches a block")
    asyncio.run(run(p.parse_args()))
