"""Check that a question is answered and the stand-in is reported when the hosted embedder fails.

    uv run python infra/hosted/check_stand_in.py --domain bookrag.localhost --state state.json

Needs the account and book of `check_backup.py`, a copy started with EMBEDDING_PROVIDER=cloudflare
and a wrong key, and Ollama just restarted: the first question then waits for the local model to
load, and its time is printed. Steps: .github/workflows/hosted-check.yml.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from check import PROJECT, Site, ask, check, docker
from check_backup import QUESTIONS, sign_in_again

METRIC = "hosted_embedder_failures_in_a_row"
READ = (
    "import urllib.request as u; print(u.urlopen('http://127.0.0.1:8080/metrics').read().decode())"
)


def failures() -> float | None:
    """The number at /metrics, which is closed from the outside; None if it is not there."""
    for line in docker("exec", f"{PROJECT}-api-1", "python", "-c", READ).splitlines():
        if line.startswith(f"{METRIC} "):
            return float(line.split()[1])
    return None


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--domain", required=True)
    parser.add_argument("--state", required=True, type=Path)
    args = parser.parse_args()
    site = Site(args.domain)
    state = json.loads(args.state.read_text(encoding="utf-8"))
    token = sign_in_again(site, state["account"])

    started = time.monotonic()  # the API was just started again and has no health check
    while site.call("GET", "/backend/healthz")[0] != 200:
        check("the API is up within 60 s", time.monotonic() - started < 60)
        time.sleep(1)
    seen = failures()
    check("before a question the metric is there and 0", seen == 0, seen)
    for number in range(QUESTIONS):
        seconds, events, passages = ask(site, token, state["book"], number)
        answered = events[-1:] == ["done"] and bool(passages)
        check(
            f"question {number + 1} is answered, passages after {seconds:.1f} s", answered, events
        )
    seen = failures()
    check("the metric shows the stand-in", bool(seen), seen)


if __name__ == "__main__":
    main()
