"""One run of the scaling test (#512): set the copies and the rule, send the load, write one result.

    uv run --no-project --with psutil python run.py NAME --steps 20:45,160:120 --rule cpu

STEPS is "users:seconds held", each after a 15 s rise (load.js). With two or more steps the last
one is the jump, and recovery is counted from the moment its rise begins.
Writes results/NAME.json (summary, committed) and raw/NAME.log (one line per request, not).
"""

import argparse
import itertools
import json
import os
import platform
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

import psutil

HERE = Path(__file__).parent
K6 = "grafana/k6@sha256:3d8e5c7f1d53ec59408c2ffbd9943602a0985ffcbd4a2430ec00f3ffca89796e"
RISE = 15
WINDOW = 10
START_LIMIT_MS, ERROR_LIMIT = 1000, 0.01
RULES = "hpa,scaledobject"


def sh(*cmd: str, stdin: str | None = None, check: bool = True) -> str:
    r = subprocess.run(cmd, input=stdin, capture_output=True, text=True, encoding="utf-8")
    if check and r.returncode:
        raise SystemExit(f"{' '.join(cmd)}\n{r.stderr}")
    return r.stdout


def kube(*args: str, stdin: str | None = None) -> str:
    return sh("docker", "exec", "-i", "scale512-k3s-1", "kubectl", *args, stdin=stdin)


def pods(app: str) -> list[dict]:
    return json.loads(kube("get", "pod", "-l", f"app={app}", "-o", "json"))["items"]


def set_copies(app: str, copies: int) -> None:
    """No rule, exactly `copies` ready copies, and none still stopping."""
    kube("delete", RULES, "--all", "--wait=true")
    kube("scale", f"deploy/{app}", f"--replicas={copies}")
    deadline = time.time() + 180
    while time.time() < deadline:
        found = pods(app)
        ready = [p for p in found if ready_at(p) and "deletionTimestamp" not in p["metadata"]]
        if len(found) == len(ready) == copies:
            return
        time.sleep(1)
    raise SystemExit(f"{app}: not {copies} ready copies after 180 s")


def apply_rule(app: str, rule: str, target: str) -> None:
    text = (HERE / "k8s" / f"rule-{rule}.yaml").read_text(encoding="utf-8")
    kube("apply", "-f", "-", stdin=text.replace("APP", app).replace("TARGET", target))


def ts(text: str) -> float:
    return datetime.fromisoformat(text).timestamp()


def ready_at(pod: dict) -> float | None:
    for c in pod["status"].get("conditions", []):
        if c["type"] == "Ready" and c["status"] == "True":
            return ts(c["lastTransitionTime"])
    return None


# Printed every 5 s into one stream per container, so that sampling costs little. A loop runs while
# its own file FLAG exists: neither container has pkill, and killing `docker exec` leaves the loop.
DB_LOOP = """touch FLAG; while [ -e FLAG ]; do echo "t $(date +%s)"; head -1 /proc/stat
psql -U bookrag -d bookrag -tAc "select 'conns ' || count(*) from pg_stat_activity
where backend_type = 'client backend' and client_addr is not null"
psql -U bookrag -d bookrag -tAc "select 'jobs ' || status || ' ' || count(*)
from procrastinate_jobs group by status"
sleep 5; done"""
K3S_LOOP = """touch FLAG; while [ -e FLAG ]; do echo "t $(date +%s)"
kubectl get hpa --no-headers 2>/dev/null | sed 's/^/hpa /'
kubectl top pod -l app=APP --no-headers 2>/dev/null | sed 's/^/top /'
sleep 5; done"""


class Sampler:
    """Reads a loop's output from a container into lines of (time, words)."""

    def __init__(self, container: str, loop: str) -> None:
        self.rows: list[tuple[int, list[str]]] = []
        self.flag = f"/tmp/sample-{time.time_ns()}"
        self.p = subprocess.Popen(
            ["docker", "exec", container, "sh", "-c", loop.replace("FLAG", self.flag)],
            stdout=subprocess.PIPE,
            text=True,
        )
        self.t = threading.Thread(target=self._read, daemon=True)
        self.t.start()

    def _read(self) -> None:
        now = 0
        assert self.p.stdout
        for line in self.p.stdout:
            words = line.split()
            if words and words[0] == "t":
                now = int(words[1])
            elif words:
                self.rows.append((now, words))

    def stop(self, container: str) -> None:
        """Raises if the loop does not end: one left behind loads every later run."""
        sh("docker", "exec", container, "rm", self.flag)
        self.p.wait(30)
        self.t.join(5)


def in_docker(pid: int) -> bool:
    """Linux only: containers are ordinary processes there, told apart by their control group."""
    try:
        return "docker" in Path(f"/proc/{pid}/cgroup").read_text()
    except OSError:
        return False


def processor() -> str:
    info = Path("/proc/cpuinfo")
    if info.exists():
        for ln in info.read_text().splitlines():
            if ln.startswith("model name"):
                return ln.split(":", 1)[1].strip()
    return platform.processor()


def other_programs() -> dict[int, float]:
    """Processor seconds used so far by programs outside Docker (and its virtual machine)."""
    out = {}
    for p in psutil.process_iter(["name", "cpu_times"]):
        name, t = (p.info["name"] or "").lower(), p.info["cpu_times"]
        ours = name.startswith(("vmmem", "com.docker", "docker", "wsl", "containerd"))
        if t and p.pid and not ours and not in_docker(p.pid):
            out[p.pid] = t.user + t.system
    return out


def pct(xs: list[float], q: float) -> float | None:
    return sorted(xs)[min(len(xs) - 1, int(q * len(xs)))] if xs else None


def windows(rows: list[list[str]], t0: float, begin: float, end: float) -> list[dict]:
    out = []
    at = begin
    while at + WINDOW <= end + 0.5:
        now = [r for r in rows if at <= int(r[1]) / 1000 < at + WINDOW]
        chat = [r for r in now if r[0] == "chat"]
        bad = sum(r[4] != "1" for r in now)
        p95 = pct([float(r[2]) for r in chat], 0.95)
        out.append(
            {
                "s": round(at - t0),
                "chats": len(chat),
                "requests": len(now),
                "failed": bad,
                "start_p50": pct([float(r[2]) for r in chat], 0.5),
                "start_p95": p95,
                "read_p95": pct([float(r[3]) for r in now if r[0] == "read"], 0.95),
                "ok": bool(now) and (p95 or 0) <= START_LIMIT_MS and bad <= ERROR_LIMIT * len(now),
            }
        )
        at += WINDOW
    return out


def recovery(ws: list[dict]) -> int | None:
    """Seconds from the jump until every later window is inside the limits; None: never."""
    after = [w for w in ws if w["s"] >= 0]
    good = None
    for w in reversed(after):
        if not w["ok"]:
            break
        good = w["s"]
    return good


def main() -> None:
    a = argparse.ArgumentParser()
    a.add_argument("name")
    a.add_argument("--steps", required=True)
    a.add_argument("--copies", type=int, default=1, help="at the start")
    a.add_argument("--rule", choices=["cpu", "answers"])
    a.add_argument("--target", default="60")
    a.add_argument("--stop-one-at", type=int, help="seconds after the last step's rise began")
    args = a.parse_args()
    steps = [tuple(map(int, s.split(":"))) for s in args.steps.split(",")]
    set_copies("api", args.copies)
    if args.rule:
        apply_rule("api", args.rule, args.target)
    (HERE / "raw").mkdir(exist_ok=True)
    (HERE / "results").mkdir(exist_ok=True)
    log = HERE / "raw" / f"{args.name}.log"
    log.unlink(missing_ok=True)
    samplers = {
        "scale512-db-1": Sampler("scale512-db-1", DB_LOOP),
        "scale512-k3s-1": Sampler("scale512-k3s-1", K3S_LOOP.replace("APP", "api")),
    }
    others, wall = other_programs(), time.time()
    stats: list[str] = []
    k6 = subprocess.Popen(
        ["docker", "run", "--rm", "--name", "k6-scale512", "--network", "scale512_default",
         *(["--user", f"{os.getuid()}"] if hasattr(os, "getuid") else []),
         "--memory", "1g", "-v", f"{HERE.parent / 'load'}:/load:ro", "-v", f"{HERE}:/s",
         "-e", f"STEPS={args.steps}", "-e", "API=http://172.30.12.20", K6, "run", "--quiet",
         f"--console-output=/s/raw/{log.name}", "/s/load.js"],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
    )  # fmt: skip
    jump_after = sum(RISE + hold for _, hold in steps[:-1])
    stopped = None
    while k6.poll() is None:
        if args.stop_one_at and not stopped and time.time() - wall > jump_after + args.stop_one_at:
            name = pods("api")[0]["metadata"]["name"]
            kube("delete", "pod", name, "--wait=false")
            stopped = {"copy": name, "at": time.time()}
        stats.append(sh("docker", "stats", "--no-stream", "--format",
                        "{{.Name}},{{.CPUPerc}},{{.MemUsage}}", check=False))  # fmt: skip
        time.sleep(3)
    k6_out = k6.stdout.read() if k6.stdout else ""
    spent = time.time() - wall
    after = other_programs()
    for name, s in samplers.items():
        s.stop(name)

    lines = [ln.split('msg="')[1].split('"')[0] for ln in log.read_text("utf-8").splitlines()
             if 'msg="' in ln]  # fmt: skip
    t_start = int(next(x for x in lines if x.startswith("start,")).split(",")[1]) / 1000
    rows = [r for r in (x.split(",") for x in lines) if r[0] in ("chat", "read")]
    jump, end = t_start + jump_after, t_start + sum(RISE + h for _, h in steps)
    ws = windows(rows, jump, t_start, end)

    copies = []
    for p in pods("api"):
        state = p["status"]["containerStatuses"][0]
        copies.append(
            {
                "created": round(ts(p["metadata"]["creationTimestamp"]) - jump),
                "ready": round(r - jump) if (r := ready_at(p)) else None,
                "restarts": state["restartCount"],
                "last_state": state.get("lastState") or None,
            }
        )
    events = json.loads(kube("get", "events", "-o", "json"))["items"]
    rescales = [
        {"s": round(ts(e["lastTimestamp"]) - jump), "message": e["message"]}
        for e in events
        if e.get("reason") == "SuccessfulRescale" and e.get("lastTimestamp")
        and t_start <= ts(e["lastTimestamp"]) <= end + 60
    ]  # fmt: skip
    db, k3s = samplers["scale512-db-1"].rows, samplers["scale512-k3s-1"].rows
    cpu = [(t, [int(x) for x in w[1:9]]) for t, w in db if w[0] == "cpu"]
    vm, steal = [], []
    for (_, b), (t, c) in itertools.pairwise(cpu):
        d = [y - x for x, y in zip(b, c, strict=True)]
        vm.append((t, round(100 * (1 - (d[3] + d[4]) / max(1, sum(d))))))
        steal.append((t, round(100 * d[7] / max(1, sum(d)), 1)))
    held = [v for t, v in vm if jump + RISE <= t <= end]
    stolen = [v for t, v in steal if jump + RISE <= t <= end]
    peak: dict[str, dict[str, float]] = {}
    for block in stats:
        for ln in block.splitlines():
            name, c, m = ln.split(",")
            if name.startswith(("scale512-", "k6-scale512")):
                used = m.split("/")[0].strip()
                mb = float(used.rstrip("GMKiB")) * (1024 if "GiB" in used else 1)
                got = peak.setdefault(name, {"cpu_max": 0, "mem_mb_max": 0})
                got["cpu_max"] = max(got["cpu_max"], float(c.rstrip("%")))
                got["mem_mb_max"] = max(got["mem_mb_max"], round(mb))
    levels = []
    at = t_start
    for users, hold in steps:
        inside = [r for r in rows if at + RISE <= int(r[1]) / 1000 < at + RISE + hold]
        chat = [r for r in inside if r[0] == "chat"]
        total = pct([float(r[3]) for r in chat], 0.5) or 0
        levels.append(
            {
                "users": users,
                "requests": len(inside),
                "chats": len(chat),
                "per_s": round(len(inside) / hold, 1),
                "failed": sum(r[4] != "1" for r in inside),
                "start_p50": pct([float(r[2]) for r in chat], 0.5),
                "start_p95": pct([float(r[2]) for r in chat], 0.95),
                "chat_total_p50": total,
                "read_p95": pct([float(r[3]) for r in inside if r[0] == "read"], 0.95),
                "answers_in_progress": round(sum(float(r[3]) for r in chat) / 1000 / hold, 1),
            }
        )
        at += RISE + hold
    alive = [max(0, end - max(jump, jump + c["created"])) for c in copies]
    result = {
        "name": args.name, "steps": args.steps, "copies_at_start": args.copies, "rule": args.rule,
        "target": args.target if args.rule else None,
        "started": datetime.fromtimestamp(t_start).isoformat(timespec="seconds"),
        "recovery_s": recovery(ws) if len(steps) > 1 else None,
        "copy_minutes_after_jump": round(sum(alive) / 60, 2),
        "levels": levels, "rescales": rescales, "copies": copies, "stopped": stopped,
        "db_connections_max": max((int(w[1]) for _, w in db if w[0] == "conns"), default=None),
        "machine_cpu_pct_hold": {"median": pct(held, 0.5), "max": max(held, default=None),
                                 "min": min(held, default=None)},
        # Taken by other virtual machines on the same host (always 0 on the PC).
        "steal_pct_hold": {"median": pct(stolen, 0.5), "max": max(stolen, default=None)},
        "other_programs_cpu_pct": round(
            100 * sum(max(0, t - others.get(p, 0)) for p, t in after.items() if p in others)
            / spent / (psutil.cpu_count() or 1), 1),
        "containers_peak": peak,
        "hpa": [[round(t - jump), " ".join(w[2:7])] for t, w in k3s if w[0] == "hpa"],
        "top": [[round(t - jump), w[2], w[3]] for t, w in k3s if w[0] == "top"],
        "windows": ws, "k6_exit": k6.returncode, "k6_out": k6_out[-600:],
        "hardware": {"machine": platform.node(), "processor": processor(),
                     "cpus": psutil.cpu_count(),
                     "memory_gb": round(psutil.virtual_memory().total / 2**30, 1),
                     "docker": sh("docker", "info", "--format",
                                  "{{.NCPU}} cpus, {{.MemTotal}} B").strip(),
                     "limits": "API copy 0.5 cpu, 768 MB; database 1 cpu, 1 GB"},
    }  # fmt: skip
    (HERE / "results" / f"{args.name}.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    short = {k: result[k] for k in ("name", "recovery_s", "copy_minutes_after_jump", "rescales",
                                    "copies", "db_connections_max", "machine_cpu_pct_hold",
                                    "steal_pct_hold", "other_programs_cpu_pct", "containers_peak",
                                    "k6_exit")}  # fmt: skip
    print(json.dumps(short))
    for lv in levels:
        print(json.dumps(lv))
    for w in ws:
        print(f"{w['s']}:{'ok' if w['ok'] else 'MISS'}({w['start_p95'] or 0:.0f})", end=" ")
    print()


if __name__ == "__main__":
    main()
