"""Runs the comparison from the host, against the stack of compose.yaml (#419).

Start the stack first, then `python run.py <part> [--smoke]` with part =
setup, measure, measure-setting, measure-own-db, failures-postgres, failures-redis,
worker-kill-redis-quiet, worker-kill-redis-arriving or report.
The two failures parts may run at the same time, and so may the two worker-kill parts, but not with
failures-redis, which kills the server they use. None may run during `measure`. Killing a server has
to happen from outside its container.

It no longer runs on today's code: the app's image has no Procrastinate since the queue moved to
Redis (#502). To repeat it, check out commit fe797c0. The results stay valid for what they compared.
"""

from __future__ import annotations

import json
import platform
import subprocess
import sys
import time
from pathlib import Path

import stats

HERE = Path(__file__).parent
SMOKE = "--smoke" in sys.argv
OUT = "smoke" if SMOKE else "full"
COMPOSE = ["docker", "compose", "-f", str(HERE / "compose.yaml")]


FOLLOW_UPS = {
    "setting": ["postgres-nowait"],
    "own-db": ["postgres-own-db", "postgres-own-db-nowait"],
}


def output(*args: str) -> str:
    return subprocess.run(args, check=True, capture_output=True, text=True).stdout.strip()


def driver_command(*args: str, redis_db: int = 0) -> list[str]:
    env = ["-e", f"REDIS_URL=redis://redis:6379/{redis_db}"]
    return [*COMPOSE, "exec", "-T", *env, "driver", "python", "driver.py", *args]


def driver(*args: object, redis_db: int = 0) -> None:
    subprocess.run(driver_command(*map(str, args), redis_db=redis_db), check=True)


def hardware(part: str, out: str) -> None:
    """Read at run time, so the result names the machine it ran on."""
    info = json.loads(output("docker", "info", "--format", "{{json .}}"))
    row = {
        "part": "hardware",
        "for": part,
        "at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "machine": "PC",  # the one it ran on; no computer name in a public repository
        "processor": platform.processor(),
        "docker_cpus": info["NCPU"],
        "docker_memory_gb": round(info["MemTotal"] / 2**30, 1),
        "commit": output("git", "-C", str(HERE), "rev-parse", "HEAD"),
        "containers": {
            name: output(
                "docker",
                "inspect",
                f"queue-compare-{name}-1",
                "--format",
                "{{.Image}} cpus={{.HostConfig.NanoCpus}} mem={{.HostConfig.Memory}}",
            )
            for name in ("db", "queue-db", "redis", "driver")
        },
        "other_containers": len(output("docker", "ps", "-q").split()) - 4,
    }
    with (HERE / out).open("a", newline="\n") as f:
        f.write(json.dumps(row) + "\n")


def server_kill(queue: str) -> None:
    service = {"postgres": "db", "redis": "redis"}[queue]
    container = f"queue-compare-{service}-1"
    driver("reset", queue)
    state = f"/tmp/burst-{queue}.json"
    sender = subprocess.Popen(
        driver_command("burst", queue, "30", state), stdout=subprocess.PIPE, text=True
    )
    assert sender.stdout is not None
    assert sender.stdout.readline().strip() == "sending"
    time.sleep(5)
    subprocess.run(["docker", "kill", container], check=True, stdout=subprocess.DEVNULL)
    print(sender.communicate()[0], end="")
    subprocess.run(["docker", "start", container], check=True, stdout=subprocess.DEVNULL)
    check = (
        ["pg_isready", "-U", "postgres", "-h", "127.0.0.1", "-d", "bench"]
        if queue == "postgres"
        else ["redis-cli", "ping"]
    )
    for _ in range(60):
        ready = subprocess.run(
            ["docker", "exec", container, *check], capture_output=True, text=True
        )
        if ready.returncode == 0 and "LOADING" not in ready.stdout:
            break
        time.sleep(1)
    driver("drain", queue, state, f"results/{OUT}.jsonl")


def main() -> None:
    part = sys.argv[1]
    out = f"results/{OUT}.jsonl"
    if part == "report":
        rows = [json.loads(x) for x in (HERE / "results" / f"{OUT}.jsonl").open()]
        steps = [r for r in rows if r["part"] in ("ramp", "history") and not r.get("machine_busy")]
        print(json.dumps(stats.limits(steps, 1 if SMOKE else 3), indent=2))
        for suffix, queues in FOLLOW_UPS.items():
            path = HERE / "results" / f"{OUT}-{suffix}.jsonl"
            if not path.exists():
                continue
            rows = [json.loads(x) for x in path.open()]
            steps = [
                r for r in rows if r["part"] in ("ramp", "history") and not r.get("machine_busy")
            ]
            for queue in queues:
                print(json.dumps(stats.limits(steps, 1 if SMOKE else 3, queue), indent=2))
        return
    if part == "setup":
        driver("setup")
        return
    if (suffix := part.removeprefix("measure-")) in FOLLOW_UPS:
        out = f"results/{OUT}-{suffix}.jsonl"
    hardware(part, out)
    if part in ("measure", *(f"measure-{s}" for s in FOLLOW_UPS)):
        rates, seconds, history = (
            ("10,100,1600", 5, 20_000) if SMOKE else ("10,50,100,200,400,800,1600", 30, 500_000)
        )
        if part == "measure-own-db" and not SMOKE:
            rates = "50,100,200,400,800"  # 10 is held by every queue so far
        only = [int(a) for a in sys.argv[2:] if a.isdigit()]  # e.g. `measure 2 3` to go on
        for repeat in only or range(1, 2 if SMOKE else 4):
            driver(part.replace("-", "_"), rates, seconds, repeat, history, out)
    elif part == "failures-postgres":
        driver("overlap", "postgres", 0, out)
        driver("long_job", "postgres", 0, 1, out)
        for recover in (0, 1):
            driver("worker_kill", "postgres", recover, 1, 600, 90, out)
        server_kill("postgres")
    elif part == "failures-redis":
        for lock in (0, 1):
            driver("overlap", "redis", lock, out)
            driver("long_job", "redis", lock, 1, out)
        driver("long_job", "redis", 0, 0, out)
        server_kill("redis")
    elif part in ("worker-kill-redis-quiet", "worker-kill-redis-arriving"):
        # Each has its own Redis database, so the two waits of 13 minutes can run together.
        arriving = int(part.endswith("arriving"))
        idle, horizon = (10, 60) if SMOKE else (600, 780)
        args = ("worker_kill", "redis", 0, arriving, idle, horizon, out)
        driver(*args, redis_db=1 + arriving)
    else:
        raise SystemExit(f"unknown part {part}")


if __name__ == "__main__":
    main()
