"""The programs that the test starts next to itself: Redis, and the app's check of the vectors.

The check runs exactly as a person or the worker starts it, so its time and memory include Python's
start and the imports.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import bench
from ships_lib import parse_check

QDRANT_URL = "http://127.0.0.1:6334"
REDIS_PORT = 6399  # the package may have started a server of its own on the usual port
POLL_S = 0.05

# As the worker hands them to the check (worker.py, `start_check`).
ENV = {
    "DATABASE_URL": bench.ASYNC_DSN,
    "REDIS_URL": f"redis://127.0.0.1:{REDIS_PORT}/0",
    "QDRANT_URL": QDRANT_URL,
}


def start_redis() -> subprocess.Popen:
    process = subprocess.Popen(
        ["redis-server", "--port", str(REDIS_PORT), "--save", "", "--appendonly", "no"],
        cwd="/tmp",
        stdout=subprocess.DEVNULL,
    )
    for _ in range(100):
        ping = subprocess.run(
            ["redis-cli", "-p", str(REDIS_PORT), "ping"], capture_output=True, text=True
        )
        if ping.stdout.strip() == "PONG":
            return process
        time.sleep(0.1)
    raise RuntimeError("Redis did not start")


def _memory(pid: int) -> dict[str, int]:
    """Bytes: `VmHWM`, the highest so far as the kernel keeps it, and `RssAnon`, the part that is
    the process's own now. Empty once the process has ended."""
    out = {}
    try:
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            key, _, rest = line.partition(":")
            if key in ("VmHWM", "RssAnon"):
                out[key] = int(rest.split()[0]) * 1024
    except OSError:
        return {}
    return out


def run_check(log: Path, *, full: bool = False) -> dict:
    """One pass of the check program. Raises if it does not report a finished pass."""
    command = [sys.executable, "-m", "book_rag_worker.vector_check", *(["--full"] if full else [])]
    before = log.stat().st_size if log.exists() else 0
    highest: dict[str, int] = {}
    # Not from the bundle's folder: `-m` puts the current folder first on the module path.
    with log.open("ab") as out:
        started = time.time()
        t = time.perf_counter()
        process = subprocess.Popen(
            command, cwd="/tmp", env={**os.environ, **ENV}, stdout=out, stderr=subprocess.STDOUT
        )
        while process.poll() is None:
            for key, value in _memory(process.pid).items():
                highest[key] = max(highest.get(key, 0), value)
            time.sleep(POLL_S)
        wall = time.perf_counter() - t
    with log.open("rb") as f:
        f.seek(before)
        text = f.read().decode("utf-8", "replace")
    return {
        "code": process.returncode,
        "wall_s": round(wall, 2),  # up to POLL_S too long
        **parse_check(text),
        "started": started,
        "own_mib": round(highest["RssAnon"] / 2**20, 1),
        "with_shared_mib": round(highest["VmHWM"] / 2**20, 1),
    }
