"""Can this app run on Kubernetes (#512)? Pass/fail checks; plan and limits: FEASIBILITY.md.

    PYTHONPATH=../load uv run --frozen --with psutil python checks.py MODE PART   (after up.sh)

MODE is smoke or full, PART is app, scale or failure.

The three parts need nothing from each other, so each can have a machine of its own. "app" needs
up.sh to be started with WEB=1. Writes results/checks.json after every check; a failed check does
not stop the later ones.
"""

import json
import subprocess
import sys
import time
import traceback
from collections.abc import Callable
from datetime import UTC, datetime
from functools import partial
from pathlib import Path

import httpx
import run
import setup_data  # experiments/load

HERE = Path(__file__).parent

URL = "http://localhost:18512"
ORIGIN = "http://localhost:3000"  # BETTER_AUTH_URL in k8s/whole.yaml
SMOKE, PART = sys.argv[1] == "smoke", sys.argv[2]
MAX = 3  # copies: the database connections allow no more (docs/operations/api-processes.md)


def until(what: str, seconds: float, test: Callable[[], object]) -> float:
    """Seconds until `test` is true; raises when it takes too long."""
    begin = time.time()
    while time.time() - begin < seconds:
        if test():
            return round(time.time() - begin, 1)
        time.sleep(1)
    raise RuntimeError(f"not within {seconds:.0f} s: {what}")


def load(name: str, steps: str, *options: str) -> dict:
    """One run of run.py; returns its result."""
    sys.argv = ["run.py", name, "--steps", steps, *options]
    run.main()
    result: dict = json.loads((HERE / "results" / f"{name}.json").read_text(encoding="utf-8"))
    return result


def staying(r: dict) -> int:
    return sum(not c["leaving"] for c in r["copies"])


def brief(r: dict) -> dict:
    keys = ("requests_all", "failed_requests", "failed_at_s", "failed_status", "rescales",
            "copies", "action", "recovery_s", "db_connections_max")  # fmt: skip
    return {k: r[k] for k in keys} | {
        "levels": [{k: lv[k] for k in ("users", "per_s", "start_p95")} for lv in r["levels"]]
    }


def answers(c: httpx.Client, host: str, path: str) -> bool:
    return c.get(path, headers={"Host": host}).status_code == 200


def whole() -> dict:
    """Sign up in the web app, upload a book, let the worker read it, ask: shipped commands."""
    run.kube("apply", "-f", "/k8s/whole.yaml")
    try:
        run.kube("wait", "job/whole-auth-migrate", "--for=condition=Complete", "--timeout=180s")
        run.kube(
            "wait", "deploy", "-l", "part=whole", "--for=condition=Available", "--timeout=240s"
        )
        with httpx.Client(base_url=URL, timeout=60) as c:
            web = {"Host": "web.test", "Origin": ORIGIN}
            # Ready pods reach the ingress a moment later; until then it answers 503.
            for host, path in (("web.test", "/api/auth/jwks"), ("api.test", "/readyz")):
                until(f"{host} answers", 60, partial(answers, c, host, path))
            who = {"email": f"a{time.time_ns()}@example.com", "password": "a-long-password-1"}
            r = c.post("/api/auth/sign-up/email", headers=web, json=who | {"name": "A"})
            r.raise_for_status()
            token = c.get("/api/auth/token", headers=web).raise_for_status().json()["token"]
            page = c.get("/", headers=web, follow_redirects=True).status_code
            c.cookies.clear()
            api = {"Host": "api.test"}
            no_login = c.get("/books", headers=api | {"X-Dev-User": "load-user"}).status_code
            api["Authorization"] = f"Bearer {token}"
            pdf = setup_data.make_pdf(3, seed=1, start=time.time_ns() % 10**9)
            r = c.post("/books", headers=api, data={"title": "K8s"},
                       files={"file": ("k.pdf", pdf, "application/pdf")})  # fmt: skip
            r.raise_for_status()
            book, job = r.json()["book"]["id"], r.json()["job_id"]

            def state() -> str:
                return str(c.get(f"/ingestion-jobs/{job}", headers=api).json()["status"])

            read_s = until("the book is read", 120, lambda: state() in ("succeeded", "failed"))
            r = c.post(f"/books/{book}/chat", headers=api,
                       json={"question": "Người dân sống bằng nghề gì?"})  # fmt: skip
            answered = r.status_code == 200 and "event: done" in r.text
            out = {"page": page, "without_login": no_login, "book": state(), "read_s": read_s,
                   "answered": answered}  # fmt: skip
        out["pass"] = (page, no_login, out["book"], answered) == (200, 401, "succeeded", True)
        return out
    finally:
        print(run.sh("docker", "exec", "scale512-k3s-1", "kubectl", "get", "pod", "-o", "wide",
                     check=False))  # fmt: skip
        for app in ("web", "api", "worker"):
            print(run.sh("docker", "exec", "scale512-k3s-1", "kubectl", "logs", "--tail=15",
                         f"deploy/whole-{app}", check=False))  # fmt: skip
        run.kube("delete", "-f", "/k8s/whole.yaml", "--wait=true")
        # Its worker would take books of the check on waiting books while it stops.
        run.kube("wait", "pod", "-l", "app=whole-worker", "--for=delete", "--timeout=90s")


def grow(rule: str, target: str) -> dict:
    steps = "30:20,300:60" if SMOKE else "30:30,300:120"
    r = load(f"grow-{rule}", steps, "--rule", rule, "--target", target)
    out = brief(r)
    out["pass"] = staying(r) == MAX and r["failed_requests"] <= 0.01 * r["requests_all"]
    out["within_limit_after_90s"] = r["recovery_s"] is not None and r["recovery_s"] <= 90
    return out


def shrink() -> dict:
    """From three copies and a full load to a small one; copies go while people still ask."""
    steps = "300:20,30:100" if SMOKE else "300:60,30:150"
    r = load("shrink", steps, "--copies", "3", "--rule", "cpu", "--target", "60",
             "--shrink-after", "30")  # fmt: skip
    out = brief(r)
    out["pass"] = staying(r) < 3 and r["failed_requests"] == 0
    return out


def under_load(action: str) -> dict:
    hold = 45 if SMOKE else 100
    r = load(action, f"100:{hold}", "--copies", "2", "--do", action, "--at", "30")
    out = brief(r)
    act = r["action"]
    if action == "crash":
        late = [s for s in r["failed_at_s"] if s > act["s"] + 30]
        out["pass"] = not late and act["back_s"] is not None and act["back_s"] <= 60
    elif action == "bad-update":
        out["pass"] = r["failed_requests"] == 0 and act["new_ready"] == 0 and act["old_ready"] == 2
    else:
        out["pass"] = r["failed_requests"] == 0 and act["back_s"] is not None
    return out


def workers(rule: str = "queue", target: str = "", first: int = 0) -> dict:
    """Waiting books: the rule on their number must add workers, and every book must be read.

    `first` numbers the books, so that a second run in the same database uploads new ones.
    """
    books = 30 if SMOKE else 100
    target = target or ("5" if SMOKE else "20")
    run.set_copies("api", 1)
    run.set_copies("worker", 0)  # so that all books wait before the first worker starts
    jobs, most = [], 0
    with httpx.Client(base_url=URL, headers=setup_data.HEADERS, timeout=60) as c:
        for i in range(first, first + books):
            pdf = setup_data.make_pdf(5, seed=1000 + i, start=10_000 + 5 * i)
            r = c.post("/books", files={"file": (f"w{i}.pdf", pdf, "application/pdf")},
                       data={"title": f"W{i}"})  # fmt: skip
            r.raise_for_status()
            jobs.append(r.json()["job_id"])
        run.set_copies("worker", 1)
        run.apply_rule("worker", rule, target)
        begin, left, failed, added = time.time(), set(jobs), 0, None
        while left and time.time() - begin < 600:
            ready = sum(run.ready_at(p) is not None for p in run.pods("worker"))
            if ready > most:
                most, added = ready, round(time.time() - begin)
            for j in list(left):
                st = c.get(f"/ingestion-jobs/{j}").json()["status"]
                if st in ("succeeded", "failed"):
                    left.discard(j)
                    failed += st == "failed"
            time.sleep(2)
    out = {"books": books, "seconds": round(time.time() - begin), "unread": len(left),
           "failed": failed, "most_workers": most, "last_added_s": added}  # fmt: skip
    run.set_copies("worker", 0)
    out["pass"] = most == MAX and not left and not failed
    return out


def idle_cost() -> dict:
    """Memory of Kubernetes and the scaling add-on alone, with no copy of the app running."""
    run.set_copies("api", 0)
    time.sleep(20)
    mem = run.sh("docker", "stats", "--no-stream", "--format", "{{.CPUPerc}} {{.MemUsage}}",
                 "scale512-k3s-1").strip()  # fmt: skip
    pods = run.kube("top", "pod", "-A", "--no-headers")
    return {"k3s_container": mem, "pods": [" ".join(x.split()) for x in pods.splitlines()],
            "pass": True}  # fmt: skip


def worker_stop() -> dict:
    """Not judged: seconds until a worker is gone, told to stop while it starts and later."""
    out: dict = {}
    for name, wait in (("while_starting", 0), ("after_20_s", 20)):
        run.set_copies("worker", 0)
        run.set_copies("worker", 1)  # returns within about a second of the container's start
        time.sleep(wait)
        pod = run.pods("worker")[0]["metadata"]["name"]
        log = subprocess.Popen(
            ["docker", "exec", "scale512-k3s-1", "kubectl", "logs", "-f", "--timestamps", pod],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
        )  # fmt: skip
        begin = time.time()
        run.kube("scale", "deploy/worker", "--replicas=0")
        run.kube("wait", "pod", pod, "--for=delete", "--timeout=90s")
        out[name] = {"told_at": datetime.fromtimestamp(begin, UTC).isoformat(),
                     "gone_s": round(time.time() - begin, 1),
                     "log": log.communicate(timeout=30)[0].splitlines()[-12:]}  # fmt: skip
    return out | {"pass": True}


PARTS: dict[str, list[tuple[str, Callable[[], dict]]]] = {
    "app": [
        ("whole-app", whole),
        ("workers", lambda: workers()),
        ("idle-cost", idle_cost),
        ("worker-stop", worker_stop),
    ],
    "scale": [
        ("grow-cpu", lambda: grow("cpu", "60")),
        ("grow-answers", lambda: grow("answers", "15")),
        ("shrink", shrink),
    ],
    "failure": [
        ("stop", lambda: under_load("stop")),
        ("crash", lambda: under_load("crash")),
        ("update", lambda: under_load("update")),
        ("bad-update", lambda: under_load("bad-update")),
    ],
}


def main() -> None:
    (HERE / "results").mkdir(exist_ok=True)
    out: dict = {}
    for name, check in PARTS[PART]:
        begin = time.time()
        try:
            out[name] = check()
        except (Exception, SystemExit) as e:
            traceback.print_exc()
            out[name] = {"pass": False, "error": str(e)[-1500:]}
        out[name]["took_s"] = round(time.time() - begin)
        (HERE / "results" / "checks.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
        print(f"CHECK {name}: {json.dumps(out[name])}", flush=True)
    print("SUMMARY " + json.dumps({k: v["pass"] for k, v in out.items()}))


if __name__ == "__main__":
    main()
