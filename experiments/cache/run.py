"""Runs one part of the cache comparison on this machine (#513): the right services, the hardware
in the raw results, then driver.py inside the Compose network.

    python experiments/cache/run.py setup|similar|steps-plain|steps-reranker|stores|replay [--trial]

The stack is up already, started through the GPU lock (README of docs/benchmarks/cache.md).
"""

from __future__ import annotations

import json
import os
import platform
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

HERE = Path(__file__).parent
CARD = "name,power.limit,memory.total,memory.used,temperature.gpu"


def run(*command: str, check: bool = True) -> str:
    done = subprocess.run(command, capture_output=True, text=True, encoding="utf-8")
    if check and done.returncode:
        raise SystemExit(f"{' '.join(command)}\n{done.stderr}")
    return done.stdout.strip()


def compose(*args: str) -> str:
    return run("docker", "compose", "-f", str(HERE / "compose.yaml"), *args)


def card() -> str:
    return run("nvidia-smi", f"--query-gpu={CARD}", "--format=csv,noheader")


def main() -> None:
    part, trial = sys.argv[1], "--trial" in sys.argv
    path = HERE / "results" / f"{'trial' if trial else 'full'}.jsonl"
    path.parent.mkdir(exist_ok=True)

    def note(**values: object) -> None:
        with path.open("a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps({"part": "run", "step": part, **values}) + "\n")

    if part in ("steps-reranker", "replay"):
        compose("start", "reranker")
    elif part != "setup":
        # Off for every part that does not use it, so it takes no graphics memory from the others.
        compose("stop", "reranker")
    if part != "setup":
        # A fresh Ollama for each part: nothing of an earlier part's prompts is left in it.
        compose("restart", "ollama")
        time.sleep(5)
    docker = json.loads(run("docker", "info", "--format", "{{json .}}"))
    note(
        started=datetime.now(UTC).isoformat(timespec="seconds"),
        commit=run("git", "-C", str(HERE), "rev-parse", "HEAD"),
        uncommitted=bool(run("git", "-C", str(HERE), "status", "--porcelain", "--", "*.py")),
        processor=platform.processor(),
        threads=os.cpu_count(),
        card=card(),
        docker_cpus=docker["NCPU"],
        docker_memory=docker["MemTotal"],
        docker=docker["ServerVersion"],
    )
    command = ["docker", "compose", "-f", str(HERE / "compose.yaml"), "exec", "-T", "runner"]
    command += ["python", "/exp/driver.py", part, *(["--trial"] if trial else [])]
    code = subprocess.run(command).returncode
    note(ended=datetime.now(UTC).isoformat(timespec="seconds"), exit=code, card=card())
    sys.exit(code)


if __name__ == "__main__":
    main()
