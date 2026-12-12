"""Run a mixed text and scanned PDF through the running Compose stack (#341).

It shows that the path works (upload, Tesseract in the worker, ingestion, chat) and that
citations carry PDF page numbers. It is not an accuracy measurement (that is #273).

  PAGE_READER=tesseract docker compose -p ocr341 up -d --build api worker
  uv run python experiments/pages/scan_e2e.py --pages-dir <data/pages> --work <dir outside git>
"""

from __future__ import annotations

import argparse
import bisect
import difflib
import hashlib
import itertools
import json
import re
import subprocess
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx
import pypdfium2 as pdfium
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import KeepInFrame, Paragraph

HERE = Path(__file__).parent
FONT = Path("C:/Windows/Fonts/arial.ttf")
# (source page id, kind), in PDF page order.
LAYOUT = (
    ("b00p061", "text"),
    ("b00p017", "scan"),
    ("b00p026", "scan"),
    ("b00p042", "text"),
    ("b00p054", "scan"),
    ("b01p012", "scan"),
    ("b01p040", "text"),
    ("b01p049", "scan"),
    ("b01p062", "scan"),
    ("b01p076", "text"),
)
USER = {"X-Dev-User": "scan-e2e"}


def norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def build_pdf(pages_dir: Path, out: Path) -> None:
    pdfmetrics.registerFont(TTFont("Arial", str(FONT)))
    style = ParagraphStyle("body", fontName="Arial", fontSize=11, leading=14)
    canvas = Canvas(str(out), invariant=1)
    for page_id, kind in LAYOUT:
        if kind == "scan":
            image = ImageReader(str(pages_dir / "images" / f"{page_id}.jpg"))
            width, height = image.getSize()
            size = (A4[0], A4[0] * height / width)
            canvas.setPageSize(size)
            canvas.drawImage(image, 0, 0, *size)
        else:
            text = (pages_dir / "text" / f"{page_id}.txt").read_text(encoding="utf-8")
            text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            canvas.setPageSize(A4)
            width, height = A4[0] - 80, A4[1] - 80
            frame = KeepInFrame(width, height, [Paragraph("<br/>".join(text.splitlines()), style)])
            _, used = frame.wrapOn(canvas, width, height)
            frame.drawOn(canvas, 40, A4[1] - 40 - used)
        canvas.showPage()
    canvas.save()


def sql(compose: list[str], query: str) -> list[Any]:
    """Rows of `query` as JSON objects, read with psql inside the database container."""
    wrapped = f"select coalesce(json_agg(t), '[]') from ({query}) t"
    done = subprocess.run(
        [*compose, "exec", "-T", "db", "psql", "-U", "bookrag", "-d", "bookrag", "-tAc", wrapped],
        capture_output=True,
        check=True,
    )
    rows: list[Any] = json.loads(done.stdout.decode("utf-8"))
    return rows


def ask(client: httpx.Client, book_id: str, question: str) -> dict[str, Any]:
    while True:
        started = time.perf_counter()
        response = client.post(f"/books/{book_id}/chat", json={"question": question})
        if response.status_code != 429:
            break
        time.sleep(int(response.headers.get("Retry-After", "5")))
    out: dict[str, Any] = {"status": response.status_code, "answer": "", "citations": []}
    out["seconds"] = round(time.perf_counter() - started, 1)
    for block in response.text.split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
        if "event" not in lines:
            continue
        data = json.loads(lines["data"])
        if lines["event"] == "token":
            out["answer"] += data["text"]
        elif lines["event"] == "citations":
            out["citations"] = [{k: c[k] for k in ("chunk_id", "page", "score")} for c in data]
        elif lines["event"] == "done":
            out["abstained"] = data["abstained"]
        elif lines["event"] == "error":
            out["error"] = data["message"]
    return out


def main() -> None:
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--pages-dir", type=Path, required=True)
    args.add_argument("--work", type=Path, required=True, help="where the PDF is written")
    args.add_argument("--out", type=Path, default=HERE / "results" / "scan-e2e" / "result.json")
    args.add_argument("--api", default="http://localhost:8000")
    args.add_argument("--project", default="ocr341")
    opts = args.parse_args()
    compose = ["docker", "compose", "-p", opts.project]

    opts.work.mkdir(parents=True, exist_ok=True)
    pdf = opts.work / "scan-e2e.pdf"
    build_pdf(opts.pages_dir, pdf)
    data = pdf.read_bytes()

    with httpx.Client(base_url=opts.api, headers=USER, timeout=600) as client:
        uploaded = client.post(
            "/books", files={"file": (pdf.name, data, "application/pdf")}, data={"title": "Scan"}
        )
        uploaded.raise_for_status()
        book_id, job_id = uploaded.json()["book"]["id"], uploaded.json()["job_id"]
        while True:
            job = client.get(f"/ingestion-jobs/{job_id}").json()
            if job["status"] in ("succeeded", "failed"):
                break
            time.sleep(1)

        reads = sql(
            compose,
            "select page, reader, reader_version, text, created_at from page_reads "
            f"where book_id = '{book_id}' order by page",
        )
        chunks = sql(
            compose,
            "select id, ordinal, page, text from chunks "
            f"where book_id = '{book_id}' order by ordinal",
        )

        # Seconds per page: the gap between stored reads (render, OCR, write). The first also
        # holds the parse stage, since it counts from the job's start.
        stamps = [datetime.fromisoformat(job["started_at"])]
        stamps += sorted(datetime.fromisoformat(r["created_at"]) for r in reads)
        gaps = [round((b - a).total_seconds(), 1) for a, b in itertools.pairwise(stamps)]

        # Text of each PDF page: what the reader stored, or the PDF's own text layer.
        read_text = {r["page"]: r["text"] for r in reads}
        doc = pdfium.PdfDocument(data)
        page_text = {
            n: norm(read_text.get(n) or doc[n - 1].get_textpage().get_text_bounded())
            for n in range(1, len(doc) + 1)
        }
        doc.close()

        truth = {
            page_id: norm((opts.pages_dir / "text" / f"{page_id}.txt").read_text(encoding="utf-8"))
            for page_id, _ in LAYOUT
        }
        pages = []
        for n, (page_id, kind) in enumerate(LAYOUT, start=1):
            closest = max(
                truth,
                key=lambda other: difflib.SequenceMatcher(
                    None, page_text[n], truth[other], autojunk=False
                ).ratio(),
            )
            read = n in read_text
            pages.append(
                {
                    "pdf_page": n,
                    "source": page_id,
                    "kind": kind,
                    "read_by_reader": read,
                    "chars": len(page_text[n]),
                    "closest_source": closest,
                }
            )

        # Where each chunk really lies: find it in the pages joined as the chunker joins them,
        # then map its first and last character back to PDF pages.
        joined, offsets = "", []
        for n in sorted(page_text):
            joined += " " if joined else ""
            offsets.append(len(joined))
            joined += page_text[n]
        spans: dict[str, tuple[int, int]] = {}
        wrong = []
        for c in chunks:
            text = norm(c["text"])
            start = joined.find(text)
            first = last = 0  # 0: the chunk was not found in the page texts
            if start >= 0:
                first = bisect.bisect_right(offsets, start)
                last = bisect.bisect_right(offsets, start + len(text) - 1)
            spans[c["id"]] = (first, last)
            if first != c["page"]:
                wrong.append({"ordinal": c["ordinal"], "page": c["page"], "found_on": first})

        pdf_page = {page_id: n for n, (page_id, _) in enumerate(LAYOUT, start=1)}
        answers = []
        for line in (HERE / "questions.jsonl").read_text(encoding="utf-8").splitlines():
            q = json.loads(line)
            if q["page_id"] not in pdf_page:
                continue
            reply = ask(client, book_id, q["question"])
            cited = [c["page"] for c in reply["citations"]]
            expected = pdf_page[q["page_id"]]
            covers = [
                spans[c["chunk_id"]][0] <= expected <= spans[c["chunk_id"]][1]
                for c in reply["citations"]
            ]
            answers.append(
                {
                    **q,
                    "expected_pdf_page": expected,
                    "cited_pages": cited,
                    "first_starts_there": cited[:1] == [expected],
                    "first_covers": covers[:1] == [True],
                    "any_covers": any(covers),
                    **reply,
                }
            )

    result = {
        "commit": subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip(),
        "pdf": {"sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)},
        "job": {
            k: job[k]
            for k in (
                "status",
                "error",
                "pages_flagged",
                "pages_read",
                "created_at",
                "started_at",
                "finished_at",
                "chunks_total",
            )
        },
        "reader": sorted({f"{r['reader']} {r['reader_version']}" for r in reads}),
        "seconds_per_read_page": gaps,
        "pages": pages,
        "chunks": [
            {"ordinal": c["ordinal"], "page": c["page"], "last_page": spans[c["id"]][1]}
            for c in chunks
        ],
        "chunks_with_wrong_page": wrong,
        "answers": answers,
    }
    opts.out.parent.mkdir(parents=True, exist_ok=True)
    opts.out.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {
                k: result[k]
                for k in ("job", "reader", "seconds_per_read_page", "chunks_with_wrong_page")
            },
            indent=1,
        )
    )
    for p in pages:
        print(p)
    for a in answers:
        flags = (a["first_starts_there"], a["first_covers"], a["any_covers"])
        outcome = a.get("error", "done" if "abstained" in a else "no done event")
        print(a["page_id"], a["expected_pdf_page"], a["cited_pages"], flags, outcome, a["seconds"])


if __name__ == "__main__":
    main()
