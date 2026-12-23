"""Accent-error figures of the Tesseract texts committed for #273. No OCR is run (#342).

Usage: python experiments/pages/ocr_accents/score_committed.py <pages_dir> <out_json>
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from accent_metrics import score_page, summarise

SOURCE = Path(__file__).parents[1] / "results" / "tesseract-vie-eng-UNCHECKED.json"


def main() -> None:
    pages, out = Path(sys.argv[1]), Path(sys.argv[2])
    rows = []
    for row in json.loads(SOURCE.read_text(encoding="utf-8"))["pages"]:
        reference = (pages / "text" / f"{row['id']}.txt").read_text(encoding="utf-8")
        rows.append({"id": row["id"], "set": row["set"], **score_page(reference, row["hyp"])})
    report = {
        "status": "PROVISIONAL (owner checked 3 of 50 pages, #288)",
        "source": SOURCE.name,
        "all": summarise(rows),
        "heldout": summarise([r for r in rows if r["set"] == "heldout"]),
        "dev": summarise([r for r in rows if r["set"] == "dev"]),
        "pages": rows,
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("all", "heldout", "dev")}, indent=1))


if __name__ == "__main__":
    main()
