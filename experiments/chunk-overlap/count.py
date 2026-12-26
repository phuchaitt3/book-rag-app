"""Count duplicate chunks (#412) and chunk boundaries without overlap (#414) in real books.

    uv run python experiments/chunk-overlap/count.py <book.pdf or book.json> ... > counts.jsonl

One JSON line per book. It reads no question set and measures no retrieval. A boundary is a pair
of neighbouring chunks of one section. `book.json` is the parsed book that
experiments/book-testset/fetch_book.py writes.
"""

from __future__ import annotations

import json
import statistics
import sys
from concurrent.futures import ProcessPoolExecutor
from itertools import pairwise
from pathlib import Path

from book_rag.chunking import chunk_book
from book_rag.chunking.chunker import _sentences
from book_rag.parsing import PageText, ParsedBook, Section, parse_pdf

MAX_CHARS = 1200
OVERLAP = 150


def load(path: Path) -> ParsedBook:
    if path.suffix == ".pdf":
        return parse_pdf(path.read_bytes(), title=path.stem)
    raw = json.loads(path.read_text(encoding="utf-8"))
    sections = tuple(
        Section(s["title"], s["path"], s["level"], tuple(PageText(**p) for p in s["segments"]))
        for s in raw["sections"]
    )
    return ParsedBook(raw["title"], raw["page_count"], sections)


def shared(left: str, right: str) -> int:
    """Characters at the end of `left` that `right` starts with."""
    for size in range(min(len(left), len(right)), 0, -1):
        if left.endswith(right[:size]):
            return size
    return 0


def count(path: Path) -> dict[str, object]:
    chunks = chunk_book(load(path), max_chars=MAX_CHARS, overlap=OVERLAP)
    boundaries = duplicates = without = fits_next = 0
    last_lengths: list[int] = []
    for left, right in pairwise(chunks):
        if left.section_index != right.section_index:
            continue
        boundaries += 1
        if right.text in left.text:
            duplicates += 1
            continue
        if shared(left.text, right.text):
            continue
        without += 1
        spans = _sentences(left.text, MAX_CHARS)
        last = spans[-1][1] - spans[-1][0]
        first = _sentences(right.text, MAX_CHARS)[0]
        last_lengths.append(last)
        # Could the last sentence be repeated and still leave room for the next one?
        fits_next += last + 1 + first[1] - first[0] <= MAX_CHARS
    return {
        "book": path.name,
        "chunks": len(chunks),
        "boundaries": boundaries,
        "duplicate_chunks": duplicates,
        "no_overlap": without,
        "no_overlap_last_sentence_median_chars": statistics.median(last_lengths or [0]),
        "no_overlap_last_sentence_fits_with_next": fits_next,
    }


if __name__ == "__main__":
    paths = [Path(a) for a in sys.argv[1:]]
    with ProcessPoolExecutor(4) as pool:
        for row in pool.map(count, paths):
            print(json.dumps(row, ensure_ascii=False), flush=True)
