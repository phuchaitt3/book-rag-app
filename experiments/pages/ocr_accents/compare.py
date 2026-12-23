"""Paired held-out comparison with intervals that resample the 10 books (#342).

Usage: python experiments/pages/ocr_accents/compare.py <baseline.json> <chosen.json> <out_json>
"""

from __future__ import annotations

import json
import random
import sys
from collections import defaultdict
from pathlib import Path

from accent_metrics import summarise

SEED, RESAMPLES = 273, 10_000
MEASURES = ("accent_error_rate", "cer", "mark_only_word_rate", "word_error_rate")


def main() -> None:
    old, new = (
        {r["id"]: r for r in json.loads(Path(a).read_text(encoding="utf-8"))["pages"]}
        for a in sys.argv[1:3]
    )
    assert old.keys() == new.keys()
    books: dict[str, list[str]] = defaultdict(list)
    for page in sorted(old):
        books[page.split("p")[0]].append(page)
    names, rng = sorted(books), random.Random(SEED)

    def values(pages: list[str]) -> dict[str, tuple[float, float, float]]:
        a, b = summarise([old[p] for p in pages]), summarise([new[p] for p in pages])
        return {m: (a[m], b[m], b[m] - a[m]) for m in MEASURES}

    point = values(sorted(old))
    draws = [
        values([p for name in rng.choices(names, k=len(names)) for p in books[name]])
        for _ in range(RESAMPLES)
    ]
    report: dict = {"status": "PROVISIONAL (owner checked 3 of 50 pages, #288)", "pages": len(old)}
    for m in MEASURES:
        entry: dict = {"relative_change": point[m][2] / point[m][0]}
        for i, name in enumerate(("baseline", "chosen", "difference")):
            ordered = sorted(d[m][i] for d in draws)
            low, high = ordered[int(0.025 * RESAMPLES)], ordered[int(0.975 * RESAMPLES) - 1]
            entry[name] = {"value": point[m][i], "ci95": [low, high]}
        report[m] = entry
    report["pages_with_fewer_accent_errors"] = sum(
        new[p]["distance"] - new[p]["distance_no_marks"]
        < old[p]["distance"] - old[p]["distance_no_marks"]
        for p in old
    )
    report["pages_with_higher_cer"] = sum(new[p]["distance"] > old[p]["distance"] for p in old)
    Path(sys.argv[3]).write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=1))


if __name__ == "__main__":
    main()
