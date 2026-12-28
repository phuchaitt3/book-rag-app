"""How long does a second user wait behind one user's many books, with and without the limit (#550)?

  uv run python experiments/upload-limit/wait.py            # about a minute; needs Docker
  uv run python experiments/upload-limit/wait.py --smoke    # a few seconds, writes no result

The product's own API runs in this process and its worker in one of its own, with a throw-away
Postgres and Redis and a fake embedder that takes a fixed time per chunk. In each run the worker is
off while user A sends BOOKS uploads and user B then sends one; it starts right after, so B's wait
holds every book in front of it. The wait is counted from the start of the worker's first job, so
that the start of its process is left out. "Alone" is B with nobody in front.
"""

import argparse
import asyncio
import json
import os
import platform
import statistics
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config
from httpx import ASGITransport, AsyncClient
from redis import Redis

ROOT = Path(__file__).parents[2]
sys.path[:0] = [str(ROOT / "infra" / "db"), str(ROOT / "experiments" / "load")]

from setup_data import make_pdf  # noqa: E402
from throwaway_db import postgres, redis_container, redis_url  # noqa: E402

from book_rag_api.auth import DEV_USER_HEADER  # noqa: E402
from book_rag_api.config import Settings  # noqa: E402
from book_rag_api.main import create_app  # noqa: E402

LIMIT = Settings.model_fields["max_unfinished_books"].default
CHUNK_DELAY = 0.1  # seconds per chunk; a real embedder and a real book take far longer
RUN_LIMIT = 180  # seconds for one run; the longest takes about 20


class Folder:
    """The API's file store as a local folder, which the worker reads."""

    def __init__(self, root: Path) -> None:
        self.root = root

    async def put(self, key: str, data: bytes) -> None:
        path = self.root / key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    async def read(self, key: str) -> bytes:
        return (self.root / key).read_bytes()

    async def delete(self, key: str) -> None:
        (self.root / key).unlink(missing_ok=True)


@contextmanager
def worker(url: str, broker: str, root: Path) -> Iterator[subprocess.Popen[bytes]]:
    """The worker of the load test, killed at the end; its output goes to a file in `root`."""
    env = {
        "DATABASE_URL": url,
        "REDIS_URL": broker,
        "VECTOR_STORE": "postgres",
        "STORAGE_DIR": str(root),
        "PAGE_READER": "none",
        "EMBED_BATCH_SIZE": "1",
        "FAKE_BATCH_DELAY": str(CHUNK_DELAY),
    }
    with (root / "worker.log").open("wb") as log:
        process = subprocess.Popen(
            [sys.executable, str(ROOT / "experiments" / "load" / "loadworker.py")],
            env={**os.environ, **env}, stdout=log, stderr=subprocess.STDOUT,
        )  # fmt: skip
        try:
            yield process
        finally:
            process.kill()
            process.wait()


async def one_run(
    url: str, broker: str, root: Path, pdf: bytes, *, limit: int, books: int
) -> dict[str, Any]:
    with Redis.from_url(broker) as redis:
        redis.flushall()  # the worker before this one was killed
    app = create_app(
        Settings(
            environment="test",
            database_url=url,
            redis_url=broker,
            vector_store="postgres",  # as in the recorded runs
            max_unfinished_books=limit,
        ),
        storage=Folder(root),
    )
    name = f"{limit}-{time.time_ns()}"
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as api,
    ):

        async def upload(user: str) -> Any:
            return await api.post(
                "/books",
                files={"file": ("b.pdf", pdf, "application/pdf")},
                headers={DEV_USER_HEADER: f"{user}-{name}"},
            )

        async def job_of(user: str, sent: Any) -> Any:
            path = f"/ingestion-jobs/{sent.json()['job_id']}"
            return (await api.get(path, headers={DEV_USER_HEADER: f"{user}-{name}"})).json()

        answers = [await upload("a") for _ in range(books)]
        codes = [answer.status_code for answer in answers]
        if set(codes) - {201, 429}:
            raise SystemExit(f"unexpected answers: {codes}")
        mine = await upload("b")
        mine.raise_for_status()
        with worker(url, broker, root) as process:
            deadline = time.monotonic() + RUN_LIMIT
            while (job := await job_of("b", mine))["status"] != "succeeded":
                late = time.monotonic() > deadline
                if late or job["status"] == "failed" or process.poll() is not None:
                    print((root / "worker.log").read_text(encoding="utf-8", errors="replace"))
                    raise SystemExit(f"B's book did not finish: {job}")
                await asyncio.sleep(0.2)
        jobs = [await job_of("a", answer) for answer in answers if answer.status_code == 201]
    begin = min(datetime.fromisoformat(j["started_at"]) for j in [*jobs, job])
    waited = (datetime.fromisoformat(job["finished_at"]) - begin).total_seconds()
    return {
        "limit": limit,
        "sent_by_a": books,
        "accepted_from_a": codes.count(201),
        "refused_from_a": codes.count(429),
        "b_waited_s": round(waited, 2),
        "chunks_per_book": job["chunks_total"],
    }


def hardware() -> dict[str, Any]:
    """Read at run time, so a result names the machine state it was made in."""

    def sh(*args: str) -> str:
        return subprocess.run(args, capture_output=True, encoding="utf-8", check=True).stdout

    info: dict[str, Any] = {
        "cpu": platform.processor(),
        "cores": os.cpu_count(),
        "docker": sh("docker", "info", "-f", "{{.NCPU}} CPUs, {{.MemTotal}} bytes").strip(),
        "commit": sh("git", "-C", str(ROOT), "rev-parse", "--short", "HEAD").strip(),
        "uncommitted": bool(sh("git", "-C", str(ROOT), "status", "--porcelain", "apps").strip()),
    }
    if platform.system() == "Windows":
        out = sh("powercfg", "/qh", "SCHEME_CURRENT", "SUB_PROCESSOR", "PROCTHROTTLEMAX")
        line = next((x for x in out.splitlines() if "AC Power Setting Index" in x), "")
        info["cpu_max_percent"] = int(line.split(":")[1], 16) if line else None
    return info


async def main(smoke: bool, url: str, broker: str) -> None:
    pdf = make_pdf(1, seed=1)
    books, rounds = (5, 1) if smoke else (20, 3)
    runs = []
    with tempfile.TemporaryDirectory() as folder:
        for n in range(rounds):
            arms = [("alone", LIMIT, 0), ("no limit", 0, books), ("limit", LIMIT, books)]
            for arm, limit, sent in arms if n % 2 == 0 else reversed(arms):
                result = await one_run(url, broker, Path(folder), pdf, limit=limit, books=sent)
                runs.append({"arm": arm, "round": n + 1, **result})
                print(runs[-1], flush=True)
    medians = {
        arm: statistics.median(r["b_waited_s"] for r in runs if r["arm"] == arm)
        for arm in ("alone", "no limit", "limit")
    }
    print("median seconds B waited:", medians)
    if not smoke:
        out = Path(__file__).parent / "results" / "wait.json"
        out.parent.mkdir(exist_ok=True)
        report = {"hardware": hardware(), "chunk_delay_s": CHUNK_DELAY, "median_s": medians}
        out.write_text(json.dumps({**report, "runs": runs}, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--smoke", action="store_true")
    args = parser.parse_args()
    with postgres() as pg, redis_container() as redis:
        address = pg.get_connection_url()
        config = Config(str(ROOT / "apps" / "api" / "alembic.ini"))
        config.set_main_option("sqlalchemy.url", address)
        command.upgrade(config, "head")
        asyncio.run(main(args.smoke, address, redis_url(redis)))
