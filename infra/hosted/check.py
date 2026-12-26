"""Check a running hosted copy from the outside, and record what it uses.

    uv run python infra/hosted/check.py --domain bookrag.localhost --out result.json

Steps: docs/operations/hosting.md. Needs a copy started with AUTH_SIGN_UP=open. It makes one
throwaway account, uploads a generated PDF, asks questions and deletes the book. The account
stays, so use it on a test copy, not on the real site. It talks to 127.0.0.1 whatever the domain,
and accepts the proxy's own certificate for names ending in .localhost only.
"""

from __future__ import annotations

import argparse
import http.client
import io
import json
import os
import platform
import secrets
import socket
import ssl
import statistics
import subprocess
import sys
import threading
import time
from typing import Any

PROJECT = "book-rag-hosted"
SUBJECTS = ["harbour", "orchard", "railway", "library", "glacier", "market", "theatre", "quarry"]


def tls_settings(domain: str) -> ssl.SSLContext:
    context = ssl.create_default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    if domain.endswith(".localhost"):
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    return context


class Site:
    """HTTPS to the domain, over a connection to this machine; keeps the sign-in cookies."""

    def __init__(self, domain: str) -> None:
        self.domain = domain
        self.cookies: dict[str, str] = {}
        self.tls = tls_settings(domain)

    def open(
        self,
        method: str,
        path: str,
        body: bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> http.client.HTTPResponse:
        raw = socket.create_connection(("127.0.0.1", 443), timeout=60)
        connection = http.client.HTTPSConnection(self.domain, timeout=60)
        connection.sock = self.tls.wrap_socket(raw, server_hostname=self.domain)
        sent = {"Origin": f"https://{self.domain}", **(headers or {})}
        if self.cookies:
            sent["Cookie"] = "; ".join(f"{k}={v}" for k, v in self.cookies.items())
        connection.request(method, path, body, sent)
        response = connection.getresponse()
        for header in response.headers.get_all("Set-Cookie") or []:
            name, _, value = header.split(";")[0].partition("=")
            self.cookies[name] = value
        return response

    def call(
        self, method: str, path: str, data: Any = None, headers: dict[str, str] | None = None
    ) -> tuple[int, Any]:
        body = None if data is None else json.dumps(data).encode()
        json_type = {"Content-Type": "application/json"} if body else {}
        response = self.open(method, path, body, {**json_type, **(headers or {})})
        text = response.read().decode()
        try:
            return response.status, json.loads(text)
        except ValueError:
            return response.status, text


class Usage(threading.Thread):
    """The highest memory (MB) and processor use (% of one processor) seen for each container."""

    def __init__(self) -> None:
        super().__init__(daemon=True)
        self.stop = threading.Event()
        self.peak: dict[str, dict[str, float]] = {}
        self.total = 0.0  # the highest sum at one moment, not the sum of the peaks

    def sample(self) -> None:
        out = docker("stats", "--no-stream", "--format", "{{json .}}")
        total = 0.0
        for row in map(json.loads, out.splitlines()):
            if not row["Name"].startswith(PROJECT):
                continue
            name = row["Name"].removeprefix(f"{PROJECT}-").rsplit("-", 1)[0]
            memory = megabytes(row["MemUsage"].split(" / ")[0])
            total += memory
            best = self.peak.setdefault(name, {"memory_mb": 0, "cpu_percent": 0})
            best["memory_mb"] = max(best["memory_mb"], round(memory))
            best["cpu_percent"] = max(best["cpu_percent"], float(row["CPUPerc"].rstrip("%")))
        self.total = max(self.total, total)

    def run(self) -> None:
        while not self.stop.is_set():
            self.sample()


def megabytes(text: str) -> float:
    for unit, factor in (("GiB", 1024.0), ("MiB", 1.0), ("KiB", 1 / 1024), ("B", 1 / 1024**2)):
        if text.endswith(unit):
            return float(text.removesuffix(unit)) * factor
    raise ValueError(text)


def docker(*args: str) -> str:
    return subprocess.run(["docker", *args], check=True, capture_output=True, text=True).stdout


def generated_pdf(pages: int) -> bytes:
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen.canvas import Canvas

    buffer = io.BytesIO()
    canvas = Canvas(buffer, pagesize=A4)
    for page in range(pages):
        subject = SUBJECTS[page % len(SUBJECTS)]
        y = 800
        for line in range(45):
            canvas.drawString(
                50,
                y,
                f"The {subject} on page {page + 1} opened in {1800 + page}, with {line + 2} gates.",
            )
            y -= 16
        canvas.showPage()
    canvas.save()
    return buffer.getvalue()


def check(what: str, passed: bool, seen: object = "") -> None:
    print(f"{'ok  ' if passed else 'FAIL'} {what}{'' if passed else f': {seen}'}", flush=True)
    if not passed:
        sys.exit(1)


def published_ports() -> dict[str, str]:
    """Containers of this project with a port open on the machine."""
    rows = docker("ps", "--filter", f"label=com.docker.compose.project={PROJECT}", "--format",
                  "{{.Names}}\t{{.Ports}}")  # fmt: skip
    return {
        name: ports
        for name, _, ports in (row.partition("\t") for row in rows.splitlines())
        if "->" in ports
    }


def check_entrance(site: Site) -> None:
    ports = published_ports()
    check("only the proxy has open ports", list(ports) == [f"{PROJECT}-proxy-1"], ports)

    plain = http.client.HTTPConnection("127.0.0.1", 80, timeout=10)
    plain.request("GET", "/", headers={"Host": site.domain})
    answer = plain.getresponse()
    to_https = (answer.headers.get("Location") or "").startswith(f"https://{site.domain}")
    check("plain HTTP is sent to HTTPS", answer.status == 308 and to_https, answer.status)

    status, page = site.call("GET", "/")
    check("the web app answers", status == 200 and "Book RAG" in page, status)
    for path in ("/metrics", "/readyz", "/docs", "/openapi.json", "/books/../metrics"):
        status, _ = site.call("GET", f"/backend{path}")
        check(f"{path} is closed", status == 404, status)
    status, _ = site.call("GET", "/backend/books")
    check("the API refuses a visitor", status == 401, status)
    status, _ = site.call("GET", "/backend/books", headers={"X-Dev-User": "dev-user"})
    check("the API refuses the local user header", status == 401, status)


def sign_in(site: Site, account: dict[str, str]) -> dict[str, str]:
    """Make the account, sign in, and return the header the API wants."""
    status, seen = site.call("POST", "/api/auth/sign-up/email", {**account, "name": "Check"})
    check("an account can be made while sign-up is open", status == 200, (status, seen))
    site.cookies.clear()
    wrong = {**account, "password": "not the right password"}
    status, _ = site.call("POST", "/api/auth/sign-in/email", wrong)
    check("a wrong password is refused", status == 401, status)
    status, seen = site.call("POST", "/api/auth/sign-in/email", account)
    check("sign-in works", status == 200, (status, seen))
    check("the cookies are for HTTPS only", all(c.startswith("__Secure-") for c in site.cookies))
    status, seen = site.call("GET", "/api/auth/token")
    check("the web app gives a token for the API", status == 200, (status, seen))
    return {"Authorization": f"Bearer {seen['token']}"}


def upload(site: Site, token: dict[str, str], pages: int, limit: float) -> tuple[str, float, int]:
    boundary = secrets.token_hex(8)
    head = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="check.pdf"\r\n'
        "Content-Type: application/pdf\r\n\r\n"
    )
    body = head.encode() + generated_pdf(pages) + f"\r\n--{boundary}--\r\n".encode()
    kind = {"Content-Type": f"multipart/form-data; boundary={boundary}"}
    started = time.perf_counter()
    response = site.open("POST", "/backend/books", body, {**token, **kind})
    seen = json.loads(response.read())
    check("a book is accepted", response.status == 201, seen)
    while time.perf_counter() - started < limit:
        _, job = site.call("GET", f"/backend/ingestion-jobs/{seen['job_id']}", headers=token)
        if job["status"] not in ("queued", "running"):
            break
        time.sleep(1)
    seconds = time.perf_counter() - started
    check(f"the book is ready ({seconds:.0f} s)", job["status"] == "succeeded", job)
    return seen["book"]["id"], seconds, job["chunks_total"]


def ask(site: Site, token: dict[str, str], book: str, page: int) -> tuple[float, list[str], Any]:
    """Seconds until the passages arrive (embed the question, then search), the events, and the
    passages."""
    question = f"When did the {SUBJECTS[page % len(SUBJECTS)]} on page {page + 1} open?"
    started = time.perf_counter()
    response = site.open(
        "POST",
        "/backend/chat",
        json.dumps({"question": question, "book_ids": [book]}).encode(),
        {**token, "Content-Type": "application/json"},
    )
    events, first, passages = [], 0.0, None
    for line in response:
        if line.startswith(b"event: "):
            events.append(line.decode().split()[1])
            first = first or time.perf_counter() - started
        elif line.startswith(b"data: ") and events == ["citations"]:
            passages = json.loads(line[6:])
    return first, events, passages


def hardware() -> dict[str, Any]:
    info = json.loads(docker("info", "--format", "{{json .}}"))
    return {
        "machine": os.environ.get("CHECK_MACHINE", platform.node() and "unnamed"),
        "docker_architecture": info["Architecture"],
        "docker_processors": info["NCPU"],
        "docker_memory_mb": round(info["MemTotal"] / 1024**2),
        "processor": os.environ.get("CHECK_PROCESSOR", platform.processor()),
        "limits": os.environ.get("CHECK_LIMITS", "none"),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--domain", required=True)
    parser.add_argument("--pages", type=int, default=8)
    parser.add_argument("--questions", type=int, default=10)
    parser.add_argument("--limit", type=float, default=600, help="seconds the book may take")
    parser.add_argument("--out", help="write the measurements to this JSON file")
    args = parser.parse_args()

    site = Site(args.domain)
    check_entrance(site)
    account = {
        "email": f"check-{secrets.token_hex(4)}@example.com",
        "password": secrets.token_hex(16),
    }
    token = sign_in(site, account)

    usage = Usage()
    usage.sample()
    idle = {name: peak["memory_mb"] for name, peak in usage.peak.items()}
    usage.start()
    book, seconds, chunks = upload(site, token, args.pages, args.limit)
    answers = [ask(site, token, book, page) for page in range(args.questions)]
    usage.stop.set()
    usage.join()
    whole = all(events[0] == "citations" and events[-1] == "done" for _, events, _ in answers)
    check("every question gets passages and an answer", whole, [e for _, e, _ in answers])
    status, _ = site.call("DELETE", f"/backend/books/{book}", headers=token)
    check("the book can be deleted", status == 204, status)

    waits = sorted(first for first, _, _ in answers)
    result = {
        "hardware": hardware(),
        "book": {"pages": args.pages, "chunks": chunks, "seconds": round(seconds, 1)},
        "seconds_to_passages": {
            "questions": len(waits),
            "median": round(statistics.median(waits), 2),
            "slowest": round(waits[-1], 2),
        },
        "idle_memory_mb": idle,
        "peak": usage.peak,
        "peak_total_memory_mb": round(usage.total),
    }
    print(json.dumps(result, indent=2))
    if args.out:
        with open(args.out, "w", encoding="utf-8", newline="\n") as file:
            json.dump(result, file, indent=2)
            file.write("\n")


if __name__ == "__main__":
    main()
