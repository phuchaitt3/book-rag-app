"""Jobs per worker against more workers (#467), on the running load-test stack (up.sh).

  python worker_bench.py drain r1 1x1 1x4 4x1   # <workers>x<jobs per worker>: capacity, no k6
  python worker_bench.py up 1x4                 # replace the workers and empty the tables
  python worker_bench.py big r1 1x1 1x4         # eight 500-page books: the worker's memory
  python worker_bench.py stop                   # stop and kill a worker with four running jobs

`drain` queues JOBS uploads (default 300) while the workers are stopped, starts them and takes the
rate between 20% and 80% of the completions, so start-up and tail do not count. It empties the
books and queue tables first: never point it at a database you want to keep.
Limits and pass criteria: docs/benchmarks/load-test.md, "Jobs per worker against more workers".
"""

import json
import os
import platform
import statistics
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx
from setup_data import HEADERS, make_pdf

HERE = Path(__file__).parent
API = "http://localhost:18000"
COMPOSE = ["docker", "compose", "-p", "bookrag-load", "-f", str(HERE / "compose.yaml")]


def sh(*args: str, env: dict[str, str] | None = None) -> str:
    done = subprocess.run(
        args, capture_output=True, encoding="utf-8", env={**os.environ, **(env or {})}
    )
    if done.returncode != 0:
        raise SystemExit(f"{' '.join(args)}\n{done.stderr}")
    return done.stdout.strip()


def sql(query: str) -> list[list[str]]:
    psql = ["docker", "exec", "bookrag-load-db-1", "psql", "-U", "bookrag", "-d", "bookrag"]
    out = sh(*psql, "-tAF|", "-c", query)
    return [line.split("|") for line in out.splitlines()]


def workers() -> list[str]:
    return sh(
        "docker", "ps", "-aq", "--filter", "label=com.docker.compose.project=bookrag-load",
        "--filter", "label=com.docker.compose.service=worker",
    ).split()  # fmt: skip


def replace_workers(count: int, jobs: int, delay: float = 0.3) -> None:
    env = {"WORKER_CONCURRENCY": str(jobs), "FAKE_BATCH_DELAY": str(delay)}
    sh(*COMPOSE, "up", "-d", "--no-deps", "--scale", f"worker={count}", "worker", env=env)
    if len(workers()) != count:
        raise SystemExit(f"expected {count} workers, found {len(workers())}")


def empty_tables() -> None:
    sql("TRUNCATE books, procrastinate_jobs RESTART IDENTITY CASCADE")


def upload(pdf: bytes, count: int) -> None:
    with (
        httpx.Client(base_url=API, headers=HEADERS, timeout=120) as client,
        ThreadPoolExecutor(8) as pool,
    ):

        def one(_: int) -> None:
            files = {"file": ("u.pdf", pdf, "application/pdf")}
            client.post("/books", files=files, data={"title": "u"}).raise_for_status()

        list(pool.map(one, range(count)))


def statuses() -> dict[str, int]:
    return {s: int(n) for s, n in sql("select status, count(*) from ingestion_jobs group by 1")}


def wait_until_done(count: int, limit: float) -> None:
    deadline = time.time() + limit
    while time.time() < deadline:
        now = statuses()
        if now.get("succeeded", 0) + now.get("failed", 0) >= count:
            return
        time.sleep(1)
    raise SystemExit(f"not done after {limit:.0f} s: {statuses()}")


@contextmanager
def sampling() -> Iterator[dict[str, list[float]]]:
    """Samples CPU, memory and database connections until the block ends."""
    seen: dict[str, list[float]] = {
        "worker_cpu": [], "worker_mem_mib": [], "db_cpu": [], "connections": []
    }  # fmt: skip
    stop = threading.Event()

    def mib(text: str) -> float:
        value = text.split("/")[0].strip()
        return float(value[:-3]) * {"GiB": 1024, "MiB": 1, "KiB": 1 / 1024}[value[-3:]]

    def stats() -> None:
        while not stop.is_set():
            out = sh(
                "docker", "stats", "--no-stream", "--format", "{{.Name}}|{{.CPUPerc}}|{{.MemUsage}}"
            )
            for line in out.splitlines():
                name, cpu, mem = line.split("|")
                if name.startswith("bookrag-load-worker") and not mem.startswith("0B"):
                    seen["worker_cpu"].append(float(cpu.rstrip("%")))
                    seen["worker_mem_mib"].append(mib(mem))
                elif name == "bookrag-load-db-1":
                    seen["db_cpu"].append(float(cpu.rstrip("%")))

    def connections() -> None:
        while not stop.is_set():
            rows = sql(
                "select host(client_addr), count(*) from pg_stat_activity "
                "where backend_type = 'client backend' and client_addr is not null group by 1"
            )
            ips = set(
                sh(
                    "docker", "inspect", "-f",
                    "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}", *workers(),
                ).split()
            )  # fmt: skip
            seen["connections"].append(max((int(n) for ip, n in rows if ip in ips), default=0))
            time.sleep(1)

    threads = [threading.Thread(target=f, daemon=True) for f in (stats, connections)]
    for t in threads:
        t.start()
    try:
        yield seen
    finally:
        stop.set()
        for t in threads:
            t.join(30)


def hardware() -> dict[str, str]:
    """Read at run time, so a result names the laptop state it was made in."""
    info = {"machine": "laptop", "cpu": platform.processor(), "worker_limit": "1 CPU, 768 MB"}
    info["docker"] = sh(
        "docker", "info", "-f", "{{.NCPU}} CPUs, {{.MemTotal}} bytes, {{.ServerVersion}}"
    )
    if platform.system() == "Windows":
        query = ["powercfg", "/qh", "SCHEME_CURRENT", "SUB_PROCESSOR", "PROCFREQMAX"]
        lines = [x for x in sh(*query).splitlines() if "AC Power Setting Index" in x]
        info["cpu_max_mhz_hex"] = lines[0].split(":")[1].strip() if lines else "unknown"
    info["commit"] = sh("git", "-C", str(HERE), "rev-parse", "--short", "HEAD")
    return info


def measure(config: str, pdf: bytes, count: int, limit: float) -> dict[str, Any]:
    n, jobs = (int(x) for x in config.split("x"))
    replace_workers(n, jobs)
    ids = workers()
    sh("docker", "stop", *ids)
    empty_tables()
    upload(pdf, count)
    with sampling() as seen:
        sh("docker", "start", *ids)
        wait_until_done(count, limit)
    done = [float(r[0]) for r in sql(
        "select extract(epoch from finished_at) from ingestion_jobs "
        "where status = 'succeeded' order by 1"
    )]  # fmt: skip
    took = [float(r[0]) for r in sql(
        "select extract(epoch from finished_at - started_at) from ingestion_jobs "
        "where status = 'succeeded'"
    )]  # fmt: skip
    low, high = len(done) // 5, len(done) * 4 // 5
    window = done[high] - done[low] if len(done) > 5 else 0.0
    oom = sh("docker", "inspect", "-f", "{{.State.OOMKilled}}", *ids).split()
    retried = int(sql("select count(*) from procrastinate_jobs where attempts > 1")[0][0])
    return {
        "config": config,
        "jobs": count,
        "statuses": statuses(),
        "retried": retried,
        "jobs_per_s": round((high - low) / window, 2) if window else None,
        "window_s": round(window, 1),
        "job_s_median": round(statistics.median(took), 2) if took else None,
        "worker_cpu_median_max": [statistics.median(seen["worker_cpu"]), max(seen["worker_cpu"])],
        "worker_mem_mib_max": round(max(seen["worker_mem_mib"])),
        "db_cpu_median_max": [statistics.median(seen["db_cpu"]), max(seen["db_cpu"])],
        "connections_per_worker_max": max(seen["connections"]),
        "oom_killed": "true" in oom,
    }


def series(kind: str, name: str, configs: list[str], pdf: bytes, count: int, limit: float) -> None:
    out = HERE / "results" / f"{kind}-{name}.json"
    result: dict[str, Any] = {"hardware": hardware(), "runs": []}
    for config in configs:
        row = measure(config, pdf, count, limit)
        result["runs"].append(row)
        out.write_text(json.dumps(result, indent=1))
        print(time.strftime("%T"), json.dumps(row), flush=True)


def job_rows() -> list[list[str]]:
    return sql(
        "select j.status, q.status, coalesce(j.error, '') from ingestion_jobs j "
        "join procrastinate_jobs q on q.args->>'job_id' = j.id::text order by j.created_at"
    )


def wait_running(count: int) -> None:
    deadline = time.time() + 60
    while time.time() < deadline:
        rows = sql("select count(*) from ingestion_jobs where status='running' and stage='embed'")
        if int(rows[0][0]) >= count:
            return
        time.sleep(0.5)
    raise SystemExit(f"{count} jobs did not start: {job_rows()}")


def stop_check(pdf: bytes) -> None:
    """Four jobs at once: SIGTERM returns them all, SIGKILL leaves them for the sweep."""
    replace_workers(1, 4, delay=90)
    empty_tables()
    upload(pdf, 6)
    wait_running(4)
    before = time.time()
    [worker] = workers()
    sh("docker", "stop", "-t", "30", worker)
    code = sh("docker", "inspect", "-f", "{{.State.ExitCode}}", worker)
    rows = job_rows()
    interrupted = [r for r in rows if "shutdown" in r[2]]
    print(f"SIGTERM: {time.time() - before:.1f} s, exit {code}, {len(interrupted)} interrupted")
    ok = code == "0" and len(interrupted) == 4 and all(r[:2] == ["queued", "todo"] for r in rows)
    replace_workers(2, 4)
    wait_until_done(6, 60)
    per_book = {r[1] for r in sql("select book_id, count(*) from chunks group by 1")}
    missing = sql("select count(*) from chunks where embedding is null")[0][0]
    print(f"after restart: {statuses()}, chunks per book {per_book}, without vector {missing}")
    ok = ok and statuses() == {"succeeded": 6} and len(per_book) == 1 and missing == "0"

    replace_workers(1, 4, delay=90)
    empty_tables()
    upload(pdf, 4)
    wait_running(4)
    [worker] = workers()
    sh("docker", "kill", worker)
    time.sleep(12)
    sh("docker", "start", worker)
    upload(pdf, 4)
    wait_running(8)  # four left behind, four alive
    sweep = (
        "import asyncio; from datetime import timedelta; from sqlalchemy import text;"
        "from book_rag_api.db import create_engine;"
        "from book_rag_worker.config import get_worker_settings;"
        "from book_rag_worker.ingest import fail_stuck_jobs;"
        "print(asyncio.run(fail_stuck_jobs(create_engine(get_worker_settings().database_url),"
        " timedelta(seconds=10))))"
    )
    swept = sh("docker", "exec", worker, "python", "-c", sweep)
    order = [r[0] for r in job_rows()]
    print(f"SIGKILL: sweep failed {swept}, statuses oldest first {order}")
    ok = ok and swept == "4" and order == ["failed"] * 4 + ["running"] * 4
    print("stop check:", "pass" if ok else "FAIL")
    if not ok:
        raise SystemExit(1)


def main() -> None:
    command, *args = sys.argv[1:]
    count = int(os.environ.get("JOBS", "300"))
    if command == "drain":
        series("drain", args[0], args[1:], make_pdf(10, seed=999), count, 600)
    elif command == "big":
        series(
            "big", args[0], args[1:], make_pdf(500, seed=5), int(os.environ.get("BIG", "8")), 600
        )
    elif command == "up":
        n, jobs = (int(x) for x in args[0].split("x"))
        replace_workers(n, jobs)
        empty_tables()
    elif command == "stop":
        stop_check(make_pdf(10, seed=999))
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
