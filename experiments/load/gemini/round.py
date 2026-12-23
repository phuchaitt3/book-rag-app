"""One Gemini round: clipboard reply -> files -> 5-user load step -> report on the clipboard.

The reply is treated as data. Only the paths in `allowed` are written, the .sh files are never
run, and setup_data.py runs from the version committed before round 1.

  python round.py             apply the reply on the clipboard, run, report
  python round.py --run-only  no changes, only run and report
"""

import json
import re
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
BASE = "a9b5727"  # the merge commit, before any Gemini change
LOAD = "experiments/load"
DOC = "docs/benchmarks/load-test.md"
COMPOSE = ["docker", "compose", "-p", "bookrag-load", "-f", f"{LOAD}/compose.yaml"]
API = "http://localhost:18000"
SERVICE_KEYS = {
    "build", "image", "command", "entrypoint", "working_dir", "environment", "volumes", "ports",
    "depends_on", "healthcheck", "cpus", "mem_limit", "shm_size", "ulimits", "tmpfs", "expose",
    "init", "restart", "networks",
}  # fmt: skip


class Stop(Exception):
    pass


def run(cmd, timeout=600, check=True):
    p = subprocess.run(
        cmd, cwd=REPO, capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=timeout,
    )  # fmt: skip
    out = p.stdout + p.stderr
    if check and p.returncode:
        raise Stop(f"`{' '.join(cmd)}` failed (exit {p.returncode}):\n{out[-6000:]}")
    return out


def powershell(script):
    return run(["pwsh", "-NoProfile", "-Command", script], timeout=60)


def allowed(path):
    parts = path.split("/")
    if any(p in ("", ".", "..") or p[-1] in ". " for p in parts):
        return False
    if not re.fullmatch(r"[A-Za-z0-9_./-]+", path):
        return False
    low = path.lower()
    if low == DOC:
        return True
    if not low.startswith(LOAD + "/"):
        return False
    return parts[2].lower() not in ("results", ".data", "gemini")


def parse(reply):
    files, wanted, name, body = {}, [], None, []
    for line in reply.replace("\r\n", "\n").split("\n"):
        start = re.fullmatch(r"\W{0,4}=== FILE: (.+?) ===\W{0,4}", line.strip())
        send = re.fullmatch(r"\W{0,4}=== SEND: (.+?) ===\W{0,4}", line.strip())
        if start:
            if name:
                raise Stop(f"no END FILE line for {name}: the reply is cut off or mis-formatted")
            name, body = start.group(1).strip(), []
        elif "=== END FILE ===" in line and name:
            while body and not body[0].strip():
                body.pop(0)
            while body and not body[-1].strip():
                body.pop()
            if body and body[0].startswith("```"):
                body = body[1:-1] if body[-1].startswith("```") else body[1:]
            files[name] = "\n".join(body) + "\n"
            name = None
        elif name:
            body.append(line)
        elif send:
            wanted.append(send.group(1).strip())
    if name:
        raise Stop(f"no END FILE line for {name}: the reply is cut off")
    return files, wanted


def check_paths(files):
    bad = [p for p in files if not allowed(p)]
    for p in files:
        target = (REPO / p).resolve()
        if p not in bad and not target.is_relative_to(REPO.resolve()):
            bad.append(p)
    if bad:
        raise Stop("nothing was written. These paths are not allowed: " + ", ".join(bad))


def check_compose():
    """Refuse a Compose file that could reach the PC outside the repository."""
    raw = (REPO / LOAD / "compose.yaml").read_text(encoding="utf-8")
    problems = []
    for word in ("env_file", "include:", "extends"):
        if word in raw:
            problems.append(f"uses {word}")
    for var in re.findall(r"(?<!\$)\$\{?([A-Za-z_]\w*)", raw):
        if not var.startswith("FAKE_"):
            problems.append(f"reads the PC variable {var}")
    if problems:
        raise Stop("Compose file refused: " + "; ".join(problems))
    cfg = json.loads(run([*COMPOSE, "config", "--format", "json"]).strip())
    inside = [(REPO / LOAD).resolve(), (REPO / "infra").resolve()]
    for key in ("secrets", "configs"):
        if cfg.get(key):
            problems.append(f"top-level {key}")
    for kind in ("volumes", "networks"):
        for n, v in (cfg.get(kind) or {}).items():
            if v and (v.get("driver_opts") or v.get("external")):
                problems.append(f"{kind[:-1]} {n} has driver options or is external")
    for name, s in cfg["services"].items():
        extra = {k for k, v in s.items() if v is not None} - SERVICE_KEYS
        if extra:
            problems.append(f"{name}: settings {sorted(extra)}")
        for v in s.get("volumes") or []:
            if v.get("type") == "bind":
                src = Path(v["source"]).resolve()
                if not any(src.is_relative_to(d) for d in inside):
                    problems.append(f"{name}: shares {src}")
        for port in s.get("ports") or []:
            if str(port.get("published")) != "18000":
                problems.append(f"{name}: publishes port {port.get('published')}")
        build = s.get("build")
        if build:
            if Path(build["context"]).resolve() != REPO.resolve():
                problems.append(f"{name}: build context {build['context']}")
            if set(build) - {"context", "dockerfile", "args", "target"}:
                problems.append(f"{name}: extra build settings")
    if problems:
        raise Stop("Compose file refused: " + "; ".join(problems))


def apply(files, number):
    if run(["git", "status", "--porcelain", "--untracked-files=no"]).strip():
        raise Stop("the worktree has uncommitted changes; nothing was written")
    for path, text in files.items():
        target = REPO / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="\n")
    run(["git", "add", "-f", "--", *files])
    if run(["git", "diff", "--cached", "--name-only"]).strip():
        run(["git", "commit", "-m", f"Gemini round {number} (unreviewed)"])
        return run(["git", "show", "--stat", "--format=%h %s", "HEAD"])
    return "no file differs from before\n"


def threshold_changes():
    diff = run(["git", "diff", BASE, "--", f"{LOAD}/k6", DOC])
    hits = [
        line for line in diff.split("\n")
        if re.match(r"[+-](?![+-])", line) and re.search(r"thresh|<=|p\(\d|rate\s*<", line)
    ]  # fmt: skip
    return "\n".join(hits) or "none"


def load_step(out, report):
    frozen = REPO / LOAD / ".setup_frozen.py"
    try:
        print("Building and starting the stack (the first build takes a while)...")
        run([*COMPOSE, "up", "-d", "--build"], timeout=1800)
        for _ in range(90):
            try:
                urllib.request.urlopen(f"{API}/load-stats", timeout=3).read()
                break
            except OSError:
                time.sleep(2)
        else:
            raise Stop("the API did not answer within 3 minutes")
        print("Seeding test books...")
        frozen.write_text(run(["git", "show", f"{BASE}:{LOAD}/setup_data.py"]), encoding="utf-8")
        run(["uv", "run", "--frozen", "python", "-P", str(frozen), "--api", API], timeout=900)
        print("Running 5 users...")
        urllib.request.urlopen(f"{API}/load-stats?reset=true", timeout=10).read()
        k6 = run(
            ["docker", "run", "--rm", "--name", "k6-gemini", "--network", "bookrag-load_default",
             "--memory", "512m", "-v", f"{REPO / LOAD}:/load:ro", "-v", f"{out}:/out",
             "-e", "VUS=5", "grafana/k6:latest", "run", "--summary-export", "/out/summary.json",
             "/load/k6/chat_reads.js"],
            timeout=600, check=False,
        )  # fmt: skip
        (out / "k6.txt").write_text(k6, encoding="utf-8")
        report.append("## k6 output (end)\n" + k6[-5000:])
        stats = urllib.request.urlopen(f"{API}/load-stats", timeout=10).read().decode()
        report.append("## load-stats\n" + stats)
    except (Stop, OSError, subprocess.TimeoutExpired) as e:
        report.append(f"## The run failed\n{e}")
    finally:
        frozen.unlink(missing_ok=True)
        logs = run([*COMPOSE, "logs", "--no-color", "--tail", "40"], check=False)
        report.append("## Container logs (end)\n" + logs[-8000:])
        print("Stopping the stack...")
        run([*COMPOSE, "down"], check=False)


def main():
    root = Path(tempfile.gettempdir()) / "gemini-rounds"
    root.mkdir(exist_ok=True)
    number = 1 + sum(1 for p in root.iterdir() if p.is_dir())
    out = root / str(number)
    out.mkdir()
    report = [f"# Round {number} report"]
    try:
        files, wanted = {}, []
        if "--run-only" not in sys.argv:
            reply = powershell(
                "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-Clipboard -Raw"
            )
            (out / "reply.txt").write_text(reply, encoding="utf-8")
            files, wanted = parse(reply)
            if not files and not wanted:
                raise Stop("no FILE or SEND lines on the clipboard: copy Gemini's reply first")
        check_paths(files)
        if files:
            report.append("## Files applied\n" + apply(files, number))
        tracked = set(run(["git", "ls-files"]).split("\n"))
        for path in wanted:
            body = (
                (REPO / path).read_text(encoding="utf-8", errors="replace")
                if path in tracked else "(not a file in the repository)"
            )  # fmt: skip
            report.append(f"## You asked for {path}\n```\n{body}\n```")
        if files or not wanted:
            run(["docker", "version"], timeout=60)
            check_compose()
            load_step(out, report)
        report.append("## Changes to pass thresholds since round 1\n" + threshold_changes())
    except Stop as e:
        report.append(f"## Stopped\n{e}")
    text = out / "report.md"
    text.write_text("\n\n".join(report), encoding="utf-8")
    powershell(f"Set-Clipboard -Value (Get-Content -Raw -Encoding utf8 '{text}')")
    print("\n".join(report)[-3000:])
    print(f"\nReport is on the clipboard. Saved at {text}")


if __name__ == "__main__":
    main()
