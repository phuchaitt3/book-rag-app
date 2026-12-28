"""Runs one part of the cache comparison on this machine (#513): the right services, the hardware
in the raw results, then driver.py inside the Compose network.

    python experiments/cache/run.py setup|similar|steps|stores|replay|replay-plain [--trial]

The stack is up already, started through the GPU lock (docs/benchmarks/cache.md).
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


def card() -> str:
    return run("nvidia-smi", f"--query-gpu={CARD}", "--format=csv,noheader")


def main() -> None:
    part, trial = sys.argv[1], "--trial" in sys.argv
    path = HERE / "results" / f"{'trial' if trial else 'full'}.jsonl"
    path.parent.mkdir(exist_ok=True)

    def note(**values: object) -> None:
        with path.open("a", encoding="utf-8", newline="\n") as f:
            f.write(json.dumps({"part": "run", "step": part, **values}) + "\n")

    if part != "setup":
        # A fresh Ollama for each part: nothing of an earlier part's prompts is left in it.
        run("docker", "restart", "i513-ollama-1")
        time.sleep(5)
    memory = run("docker", "exec", "i513-ollama-1", "printenv", "LLAMA_ARG_CACHE_RAM")
    if (part == "replay-plain") != (memory != "0"):
        raise SystemExit("only replay-plain runs with the model server's own memory on (CACHE_RAM)")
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
        prompt_memory_mib=memory,
    )
    command = ["docker", "exec", "i513-runner-1", "python", "/exp/driver.py", part]
    command += ["--trial"] if trial else []
    code = subprocess.run(command).returncode
    note(ended=datetime.now(UTC).isoformat(timespec="seconds"), exit=code, card=card())
    sys.exit(code)


if __name__ == "__main__":
    main()
