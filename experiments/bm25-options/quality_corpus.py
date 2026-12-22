"""Other real books for the quality test of design 4 (criterion 5 of ADR 0012, #423).

The 208 questions are about one book. Design 4 ranks with statistics over the whole index, so it is
only tested when other books are in the index. This fetches Vietnamese books from vi.wikisource,
chunks them as the app does and writes `DATA_DIR/other_books.jsonl` (git-ignored data; the pages are
cached, so a rerun fetches nothing). The first nine are the books searched together with the right
one in the ten-book case: histories and historical prose first, because they compete hardest.

  DATA_DIR=<dir> uv run python experiments/bm25-options/quality_corpus.py
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "book-testset"))
from fetch_book import PageSplitter, api_get, clean

from book_rag.chunking import chunk_book
from book_rag.parsing import PageText, ParsedBook, Section

DATA = Path(os.environ["DATA_DIR"])
SEARCHED = 9
MAX_CHARS = 400_000  # about 375 chunks, the ADR's normal book
MIN_PAGE_CHARS = 1_500  # skips title and contents pages
BOOKS = [
    "Việt Nam sử lược/Quyển II/1971",
    "Tam quốc diễn nghĩa (Phan Kế Bính dịch, Bùi Kỷ hiệu đính)",
    "Vũ trung tùy bút",
    "Tục tư trị thông giám",
    "Nam cực tinh huy",
    "Lá cờ thêu sáu chữ vàng",
    "Lều chõng",
    "Việc làng",
    "Hà Nội băm sáu phố phường",
    # in the index only, never searched
    "Tắt đèn",
    "Ngọn cỏ gió đùa",
    "Sống mòn",
    "Thầy trò trong khám",
    "Con nhà giàu",
    "Chúa tàu Kim Quy",
    "Nửa chừng xuân",
    "Sống mãi với Thủ Đô",
    "Ba ngày luân lạc",
    "Tiếng gọi của rừng thẳm",
    "Kinh Dịch",
    "Bộ luật Dân sự nước Cộng hòa xã hội chủ nghĩa Việt Nam 2005",
    "Công ước Liên Hiệp Quốc về Luật biển",
    "Tây sương ký",
    "Chị Đào, Chị Lý",
]


def cached(name: str, **params: str) -> dict:
    path = DATA / "pages" / (hashlib.sha256(name.encode()).hexdigest()[:20] + ".json")
    if not path.exists():
        for attempt in range(4):
            try:
                got = api_get(**params)
                break
            except OSError:
                if attempt == 3:
                    raise
                time.sleep(5 * (attempt + 1))
        path.write_text(json.dumps(got, ensure_ascii=False), encoding="utf-8")
        time.sleep(0.3)
    return json.loads(path.read_text(encoding="utf-8"))


def natural(title: str) -> list[tuple[int, int, str]]:
    return [(0, int(x), "") if x.isdigit() else (1, 0, x) for x in re.split(r"(\d+)", title) if x]


def page_text(title: str) -> str:
    html = cached("p:" + title, action="parse", page=title, prop="text", redirects="1")
    splitter = PageSplitter()
    splitter.pages, splitter._in_body = [(1, [])], 1  # any page, not only proofread scans
    splitter.feed(html["parse"]["text"])
    return clean(" ".join("".join(parts) for _, parts in splitter.pages))


def book(root: str) -> dict:
    listing = cached(
        "l:" + root, action="query", list="allpages", apprefix=root + "/",
        aplimit="200", apfilterredir="nonredirects",
    )  # fmt: skip
    sections, size = [], 0
    for title in sorted((p["title"] for p in listing["query"]["allpages"]), key=natural):
        body = page_text(title)
        if len(body) < MIN_PAGE_CHARS:
            continue
        name = title[len(root) + 1 :]
        sections.append(Section(name, name, 1, (PageText(1, body),)))
        size += len(body)
        if size >= MAX_CHARS:
            break
    chunks = [c.text for c in chunk_book(ParsedBook(root, 1, tuple(sections)))]
    return {"title": root, "chunks": chunks}


def main() -> None:
    (DATA / "pages").mkdir(parents=True, exist_ok=True)
    with (
        ThreadPoolExecutor(3) as pool,
        (DATA / "other_books.jsonl").open("w", encoding="utf-8") as f,
    ):
        for i, b in enumerate(pool.map(book, BOOKS)):
            f.write(json.dumps(b, ensure_ascii=False) + "\n")
            print(
                len(b["chunks"]),
                "searched" if i < SEARCHED else "index only",
                b["title"],
                flush=True,
            )


if __name__ == "__main__":
    main()
