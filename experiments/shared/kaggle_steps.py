"""The setup steps that Kaggle notebooks share. Guide: experiments/shared/README.md.

Runs on Kaggle, before any package is installed: standard library only. The steps were taken from
experiments/qdrant-ships/kaggle_ships.py.tmpl; apps/api/tests/test_experiment_scripts.py checks that
they still run the same commands.
"""

from __future__ import annotations

import hashlib
import io
import math
import os
import shlex
import subprocess
import sys
import tarfile
import time
import urllib.request
from pathlib import Path

WORKING = Path("/kaggle/working")
VENV = Path("/tmp/venv")
QDRANT_DIR = Path("/tmp/qdrant-bin")

# What the app ships (infra/db/Dockerfile, compose.yaml); a test fails when they differ.
PGVECTOR = "0.8.7"
PG_TEXTSEARCH = "1.6.1"
QDRANT = "1.21.0"
# Release file and its sha256. 1.21.0 is the static (musl) build: the gnu one needs GLIBC 2.43,
# newer than Kaggle has.
QDRANT_RELEASES = {
    "1.20.0": (
        "qdrant-x86_64-unknown-linux-gnu.tar.gz",
        "2361f3df0dedfef31f5444f9f15bd15d6b4a6cba6ad952daecc5fbe3867c5ee6",
    ),
    "1.21.0": (
        "qdrant-x86_64-unknown-linux-musl.tar.gz",
        "3d31e85e54cf6e461680dafdbe7d45ac6e16635ba6e7fa721e1b65c707d03e69",
    ),
}
PGDG = "/usr/share/postgresql-common/pgdg/apt.postgresql.org"
APT = "DEBIAN_FRONTEND=noninteractive apt-get install -y"


def sh(cmd: str, timeout: int = 1800) -> None:
    """Run a setup command, print the end of its output, and stop the run if it fails."""
    t = time.time()
    p = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout)
    tail = (p.stdout + p.stderr)[-600:]
    print(f"$ {cmd}\n  exit={p.returncode} {time.time() - t:.0f}s\n{tail}", flush=True)
    if p.returncode:
        raise SystemExit(f"setup failed: {cmd}")


def apt(packages: list[str]) -> None:
    sh("apt-get update -y")
    sh(f"{APT} {' '.join(packages)}")


def postgres(extra: list[str]) -> None:
    """Postgres 17 with the app's versions of its two extensions, and any `extra` apt packages."""
    sh("apt-get update -y")
    sh(f"{APT} postgresql-common")
    sh(f"{PGDG}.sh -y")
    # The current repository has newer versions only; the app's are in the archive.
    sh(
        f'echo "deb [signed-by={PGDG}.asc] '
        'https://apt-archive.postgresql.org/pub/repos/apt $(lsb_release -cs)-pgdg-archive main" '
        "> /etc/apt/sources.list.d/pgdg-archive.list && apt-get update -y"
    )
    names = [
        *extra,
        "postgresql-17",
        f"postgresql-17-pgvector='{PGVECTOR}-*'",
        f"postgresql-17-pg-textsearch='{PG_TEXTSEARCH}*'",
    ]
    sh(f"{APT} {' '.join(names)}")


def app(bundle: Path, packages: str) -> str:
    """The app from its lockfile, on the Python it pins (Kaggle has a newer one), plus `packages`.

    Returns that Python. Needs the app's files under repo/ in the bundle (kernel_template.toml).
    """
    python = f"{VENV}/bin/python"
    sh(f"{sys.executable} -m pip install -q uv")
    os.environ["UV_PROJECT_ENVIRONMENT"] = str(VENV)
    sync = f"cd {bundle}/repo && uv sync --frozen --no-dev --all-packages"
    sh(sync)
    if packages:
        sh(f"uv pip install --python {python} {packages}")
        sh(f"{sync} --inexact --check")  # fails if `packages` changed a locked one
    sh(f"uv pip freeze --python {python} > {WORKING}/results/packages.txt")
    return python


def qdrant(version: str = QDRANT, folder: Path = QDRANT_DIR) -> Path:
    """Download a Qdrant release, check its sha256 and return the program."""
    name, checksum = QDRANT_RELEASES[version]
    url = f"https://github.com/qdrant/qdrant/releases/download/v{version}/{name}"
    data = urllib.request.urlopen(url, timeout=300).read()
    if hashlib.sha256(data).hexdigest() != checksum:
        raise SystemExit(f"the Qdrant {version} download does not match its checksum")
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        tar.extractall(folder, filter="data")
    print("qdrant", [p.name for p in folder.iterdir()], flush=True)
    return folder / "qdrant"


_paused_at: float | None = None


def pause() -> None:
    """End the first cell of a two-cell notebook, so that a person can review before the second.

    An exit ends "Run All". It has no message or code: Kaggle's manual-run check would count
    either as a failed cell.
    """
    global _paused_at
    _paused_at = time.time()
    print(
        "\nPAUSED. Copy the summary above to the agent. When it says to go on, start the cell "
        "that begins with '# SECOND CELL' with its own play button.",
        flush=True,
    )
    _beep()
    raise SystemExit


def _beep() -> None:
    """Two short tones in the notebook, heard only with its tab in front. Silent elsewhere."""
    try:
        from IPython.display import Audio, display

        rate = 22050
        tone = [0.5 * math.sin(2 * math.pi * 880 * i / rate) for i in range(rate // 3)]
        display(Audio(tone + [0.0] * (rate // 6) + tone, rate=rate, autoplay=True))
    except Exception as exc:  # no sound must never fail the first cell
        print(f"[BEEP] not played: {exc}", flush=True)


def require_pause(seconds: float = 60) -> None:
    """Start of the second cell: stop when "Run All" and not a person started it."""
    if _paused_at is None:
        raise SystemExit("the first cell has not finished: run it first")
    waited = time.time() - _paused_at
    if waited < seconds:
        print(
            f"The first cell ended {waited:.0f} s ago, so 'Run All' started this cell. Nothing "
            "was run. After the review, start this cell with its own play button.",
            flush=True,
        )
        raise SystemExit


def run(bundle: Path, script: str, args: str, needs: str, packages: str) -> int:
    """Install what `needs` names, then run `script` from the bundle; returns its exit code.

    `needs`: any of `postgres`, `app`, `qdrant` and `apt:<package>`, separated by spaces.
    The script always gets `--out <results folder>`, and with `qdrant` also `--qdrant-bin <path>`.
    """
    wanted = needs.split()
    extra = [n.removeprefix("apt:") for n in wanted if n.startswith("apt:")]
    unknown = {n for n in wanted if not n.startswith("apt:")} - {"postgres", "app", "qdrant"}
    if unknown:
        raise SystemExit(f"unknown needs: {sorted(unknown)}")
    (WORKING / "results").mkdir(parents=True, exist_ok=True)

    if "postgres" in wanted:
        postgres(extra)
    elif extra:
        apt(extra)
    python = sys.executable
    if "app" in wanted:
        python = app(bundle, packages)
    elif packages:
        sh(f"{python} -m pip install -q {packages}")
    cmd = [python, script, *shlex.split(args)]
    if "qdrant" in wanted:
        cmd += ["--qdrant-bin", str(qdrant())]
    cmd += ["--out", str(WORKING / "results")]
    print("RUN", cmd, flush=True)
    rc = subprocess.run(cmd, cwd=bundle, env={**os.environ, "PYTHONUNBUFFERED": "1"}).returncode
    print(f"{script} exit code {rc}", flush=True)
    return rc
