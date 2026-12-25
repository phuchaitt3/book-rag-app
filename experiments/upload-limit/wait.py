"""How long does a second user wait behind one user's many books, with and without the limit (#550)?

  uv run python experiments/upload-limit/wait.py            # about a minute; needs Docker
  uv run python experiments/upload-limit/wait.py --smoke    # a few seconds, writes no result

The product's own API and worker run in this process against a throw-away Postgres, with the
product's queue and a fake embedder that takes a fixed time per chunk. In each run the worker is
off while user A sends BOOKS uploads and user B then sends one; it starts right after, so B's wait
holds every book in front of it. "Alone" is B with nobody in front.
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
from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config
from httpx import ASGITransport, AsyncClient

ROOT = Path(__file__).parents[2]
sys.path[:0] = [str(ROOT / "infra" / "db"), str(ROOT / "experiments" / "load")]

from setup_data import make_pdf  # noqa: E402
from throwaway_db import postgres  # noqa: E402

from book_rag.providers import FakeEmbedder  # noqa: E402
from book_rag_api.auth import DEV_USER_HEADER  # noqa: E402
from book_rag_api.config import Settings  # noqa: E402
from book_rag_api.main import create_app  # noqa: E402
from book_rag_api.models import EMBEDDING_DIM  # noqa: E402
from book_rag_worker.__main__ import init_schema  # noqa: E402
from book_rag_worker.config import WorkerSettings  # noqa: E402
from book_rag_worker.worker import build_worker  # noqa: E402

LIMIT = Settings.model_fields["max_unfinished_books"].default
CHUNK_DELAY = 0.1  # seconds per chunk; a real embedder and a real book take far longer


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


async def one_run(url: str, root: Path, pdf: bytes, *, limit: int, books: int) -> dict[str, Any]:
    worker = build_worker(
        WorkerSettings(database_url=url, storage_dir=root, page_reader="none"),
        embedder=FakeEmbedder(EMBEDDING_DIM, batch_delay=CHUNK_DELAY),
    )
    await init_schema(worker)
    app = create_app(
        Settings(environment="test", database_url=url, max_unfinished_books=limit),
        storage=Folder(root),
    )
    name = f"{limit}-{time.time_ns()}"
    async with (
        worker.app.open_async(),
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as api,
    ):

        async def upload(user: str) -> Any:
            return await api.post(
                "/books",
                files={"file": ("b.pdf", pdf, "application/pdf")},
                headers={DEV_USER_HEADER: f"{user}-{name}"},
            )

        codes = [(await upload("a")).status_code for _ in range(books)]
        if set(codes) - {201, 429}:
            raise SystemExit(f"unexpected answers: {codes}")
        mine = await upload("b")
        mine.raise_for_status()
        begin = time.perf_counter()
        working = asyncio.create_task(
            worker.app.run_worker_async(wait=False, install_signal_handlers=False)
        )
        while True:
            job = (
                await api.get(
                    f"/ingestion-jobs/{mine.json()['job_id']}",
                    headers={DEV_USER_HEADER: f"b-{name}"},
                )
            ).json()
            if job["status"] == "succeeded":
                break
            if job["status"] == "failed":
                raise SystemExit(f"B's book failed: {job}")
            await asyncio.sleep(0.05)
        waited = time.perf_counter() - begin
        await working
    await worker.engine.dispose()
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


async def main(smoke: bool, url: str) -> None:
    pdf = make_pdf(1, seed=1)
    books, rounds = (5, 1) if smoke else (20, 3)
    runs = []
    with tempfile.TemporaryDirectory() as folder:
        for n in range(rounds):
            arms = [("alone", LIMIT, 0), ("no limit", 0, books), ("limit", LIMIT, books)]
            for arm, limit, sent in arms if n % 2 == 0 else reversed(arms):
                result = await one_run(url, Path(folder), pdf, limit=limit, books=sent)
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
    if sys.platform == "win32":  # psycopg's async mode cannot run on the default loop there
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    with postgres() as pg:
        address = pg.get_connection_url()
        config = Config(str(ROOT / "apps" / "api" / "alembic.ini"))
        config.set_main_option("sqlalchemy.url", address)
        command.upgrade(config, "head")
        asyncio.run(main(args.smoke, address))
