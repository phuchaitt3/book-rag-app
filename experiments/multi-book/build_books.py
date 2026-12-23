"""Build the PDFs of the multi-book test (#460) from sources with an open licence.

  textbook-vi  pages 49-230 (four chapters) of the d2l-vi v0.14.4 release PDF, bookmarks kept
  novel        Tắt đèn, chapters I-XXVII, from vi.wikisource
  customs      Việt Nam phong tục, from the proofread pages of its scan on vi.wikisource
  law          Bộ luật Dân sự 2015, from vi.wikisource

The English textbook (OpenStax, ip.pdf) is the publisher's own file, used as it is. Wikisource's
PDF export gave no file, so its three books are typeset here from the wiki text, with the heading
of each section as visible text and as a bookmark, which is where the app's parser finds sections.
The wiki text is cached in DATA; delete a cache file to fetch it again.

  uv run --with pypdf --with reportlab python experiments/multi-book/build_books.py
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from pypdf import PdfReader, PdfWriter  # type: ignore[import-not-found,unused-ignore]
from reportlab.lib.pagesizes import A4  # type: ignore[import-untyped,unused-ignore]
from reportlab.lib.styles import ParagraphStyle  # type: ignore[import-untyped,unused-ignore]
from reportlab.pdfbase import pdfmetrics  # type: ignore[import-untyped,unused-ignore]
from reportlab.pdfbase.ttfonts import TTFont  # type: ignore[import-untyped,unused-ignore]
from reportlab.platypus import (  # type: ignore[import-untyped,unused-ignore]
    Flowable,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
)

DATA = Path(
    os.environ.get("DATA_DIR", Path(__file__).parent.parent / "book-testset" / "data" / "multi")
)
FONT = Path(os.environ.get("FONT", "C:/Windows/Fonts/arial.ttf"))
API = "https://vi.wikisource.org/w/api.php?"
TEXTBOOK_PAGES = (49, 230)  # 1-based, inclusive
LAW = "Bộ luật Dân sự nước Cộng hòa xã hội chủ nghĩa Việt Nam 2015"
ROMAN = [
    "I",
    "II",
    "III",
    "IV",
    "V",
    "VI",
    "VII",
    "VIII",
    "IX",
    "X",
    "XI",
    "XII",
    "XIII",
    "XIV",
    "XV",
    "XVI",
    "XVII",
    "XVIII",
    "XIX",
    "XX",
    "XXI",
    "XXII",
    "XXIII",
    "XXIV",
    "XXV",
    "XXVI",
    "XXVII",
]
CUSTOMS_PARTS = [  # (key prefix, number of sections, title printed in the book)
    ("I", 17, "THIÊN THỨ NHỨT. NÓI VỀ PHONG TỤC TRONG GIA TỘC"),
    ("II", 34, "THIÊN THỨ NHÌ. NÓI VỀ PHONG TỤC HƯƠNG ĐẢNG"),
    ("III", 47, "THIÊN THỨ BA. NÓI VỀ PHONG TỤC XÃ HỘI"),
]
Section = tuple[int, str, list[str]]  # level (0 = top), title, paragraphs


def wiki_texts(cache: str, titles: list[str]) -> dict[str, str]:
    """title -> wiki text, 50 titles a request (one request a page got HTTP 429)."""
    path = DATA / cache
    if path.exists():
        cached: dict[str, str] = json.loads(path.read_text(encoding="utf-8"))
        return cached
    out: dict[str, str] = {}
    for i in range(0, len(titles), 50):
        query = {
            "action": "query",
            "prop": "revisions",
            "rvprop": "content",
            "rvslots": "main",
            "format": "json",
            "formatversion": "2",
            "titles": "|".join(titles[i : i + 50]),
        }
        request = urllib.request.Request(
            API + urllib.parse.urlencode(query), headers={"User-Agent": "book-rag-app-e2e/0.1"}
        )
        with urllib.request.urlopen(request, timeout=60) as response:
            pages: list[dict[str, Any]] = json.load(response)["query"]["pages"]
        for page in pages:
            if "revisions" in page:
                out[page["title"]] = page["revisions"][0]["slots"]["main"]["content"]
    path.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    return out


def plain(wiki: str) -> str:
    """Wiki markup to plain text; keeps line breaks."""
    text = re.sub(r"(?s)<noinclude>.*?</noinclude>|<!--.*?-->|<ref[^>/]*>.*?</ref>", "", wiki)
    text = re.sub(r"(?m)^\{\||^\|\}|^\|-.*$|^\| *$", "", text)  # tables: one row a line
    text = re.sub(r"(?m)^\|(?!\})(.*)$", r"\1", text)
    text = re.sub(r'(?:style|class)="[^"]*" *\|?', "", text).replace("||", " ")
    text = re.sub(r"<br */?>", "\n", text)
    text = re.sub(r"</?[a-zA-Z][^>]*>", "", text)
    text = re.sub(r"\[\[(?:Thể loại|File|Tập tin):[^\]]*\]\]", "", text)
    text = re.sub(r"\[\[(?:[^\]|]*\|)?([^\]]*)\]\]", r"\1", text)
    # {{cnd|xã|xã-hội}} and {{cnc|hội|xã-hội}}: a word cut by the page end; keep it once.
    text = re.sub(r"\{\{cnd\|[^|}]*\|([^}]*)\}\}", r"\1", text)
    text = re.sub(r"\{\{cnc\|[^}]*\}\}", "", text)
    text = re.sub(r"\{\{(?:sic|tooltip)\|([^|}]*)\|[^}]*\}\}", r"\1", text)  # as printed
    text = re.sub(r"\{\{cách\|[^}]*\}\}|\{\{nop\}\}|\{\{rule[^}]*\}\}", " ", text)
    text = re.sub(r"\{\{ba sao\}\}", "* * *", text)
    while (
        new := re.sub(r"\{\{[^|{}]*(?:\|[^|{}=]*=[^|{}]*)*\|?([^{}]*)\}\}", r"\1", text)
    ) != text:
        text = new
    return re.sub(r"'{2,}", "", text)


def paragraphs(text: str) -> list[str]:
    return [p for line in text.splitlines() if (p := re.sub(r"\s+", " ", line).strip())]


def novel() -> list[Section]:
    texts = wiki_texts("tatden-wt.json", [f"Tắt đèn/{r}" for r in ROMAN])
    out: list[Section] = []
    for r in ROMAN:
        body = re.sub(r"(?s)^\s*\{\{đầu đề.*?\n\}\}", "", texts[f"Tắt đèn/{r}"])
        out.append((0, f"Chương {r}", paragraphs(plain(body))))
    return out


def customs_pages(index: str) -> tuple[int, int, str | None, str | None]:
    """From, to, first and last section label of a `<pages>` tag."""
    tag = re.search(r"<pages[^>]*>", index)
    assert tag, index
    found = dict(re.findall(r'\b(from|to|include|fromsection|tosection)="?(\w+)', tag.group(0)))
    first = int(found.get("from") or found["include"])
    return first, int(found.get("to", first)), found.get("fromsection"), found.get("tosection")


def customs() -> list[Section]:
    book = "Việt Nam phong tục"
    keys = ["TỰA"] + [f"{part}.{i}" for part, n, _ in CUSTOMS_PARTS for i in range(1, n + 1)]
    index = wiki_texts("vnpt-index.json", [f"{book}/{k}" for k in keys])
    scan = "Trang:Viet Nam phong tuc.pdf/"
    pages = wiki_texts("vnpt-pages.json", [f"{scan}{n}" for n in range(1, 423)])
    titles = {prefix: title for prefix, _, title in CUSTOMS_PARTS}
    out: list[Section] = []
    for key in keys:
        entry = index[f"{book}/{key}"]
        first, last, start_label, end_label = customs_pages(entry)
        text = ""
        for n in range(first, last + 1):
            page = re.sub(r"(?s)<noinclude>.*?</noinclude>", "", pages[f"{scan}{n}"])
            # A label the page does not carry (3 pages) means the section is the whole page.
            if n == last and end_label:
                page = re.split(rf'<section end="?{end_label}"? ?/>', page)[0]
            if n == first and start_label:
                page = re.split(rf'<section begin="?{start_label}"? ?/>', page)[-1]
            page = page.rstrip(" ")
            if text.endswith("-") or not text:
                text += page  # a hyphenated word cut by the page end: gia-|đình
            else:
                text += ("\n" if text.endswith("{{nop}}") else " ") + page
        body = paragraphs(plain(text))
        match = re.search(r"\| *phần *= *(.*)", entry)
        assert match, key
        heading = re.sub(r"'{2,}", "", match.group(1)).strip()
        if key == "I.16":
            heading = "XVI. CẦU TỰ"  # as printed; Wikisource's page header says VI
        prefix, _, ordinal = key.partition(".")
        # The printed heading ("XIII.— GIÁ THÚ") is among the first paragraphs, after the part's
        # title in a part's first section; the typeset heading replaces it.
        printed = [i for i, p in enumerate(body[:5]) if re.match(r"^[IVXL]+\.? ?[—-]", p)]
        body = body[printed[0] + 1 :] if printed and ordinal else body[1:]
        if ordinal == "1":
            out.append((0, titles[prefix], []))
        out.append((1 if ordinal else 0, heading, body))
    return out


def law() -> list[Section]:
    texts = wiki_texts("blds-wt.json", [f"{LAW}/Phần {i}" for i in range(1, 7)])
    out: list[Section] = []
    for i in range(1, 7):
        text = plain(texts[f"{LAW}/Phần {i}"])
        for line in paragraphs(text):
            if head := re.match(r"^(=+) *(.+?) *=+$", line):
                out.append((len(head.group(1)) - 1, head.group(2), []))
            elif out:
                out[-1][2].append(line)
    return out


class Heading(Paragraph):  # type: ignore[misc,unused-ignore]
    """A heading that carries its own bookmark, so both are always on the same page."""

    def __init__(self, title: str, level: int, key: str, style: ParagraphStyle) -> None:
        super().__init__(escape(title), style)
        self.title, self.level, self.key = title, level, key

    def draw(self) -> None:
        self.canv.bookmarkPage(self.key)
        self.canv.addOutlineEntry(self.title, self.key, level=self.level, closed=False)
        super().draw()


def typeset(name: str, title: str, sections: list[Section], break_level: int) -> Path:
    """Write DATA/<name>.pdf; a section at `break_level` or above starts a new page."""
    body = ParagraphStyle("body", fontName="Body", fontSize=11, leading=15, spaceAfter=5)
    head = ParagraphStyle(
        "head", parent=body, fontSize=13, leading=18, spaceBefore=8, keepWithNext=1
    )
    story: list[Flowable] = []
    open_levels: list[int] = []  # an outline cannot skip a level, so depth is the nesting depth
    after_empty = False
    for n, (raw_level, heading, texts) in enumerate(sections):
        while open_levels and open_levels[-1] >= raw_level:
            open_levels.pop()
        level = len(open_levels)
        open_levels.append(raw_level)
        if story and raw_level <= break_level and not after_empty:
            story.append(PageBreak())
        after_empty = not texts
        story.append(Heading(heading, level, f"s{n}", head))
        story += [Paragraph(escape(t), body) for t in texts]
    out = DATA / f"{name}.pdf"
    SimpleDocTemplate(str(out), pagesize=A4, title=title, invariant=1).build(story)
    return out


def textbook() -> Path:
    """The four chapters, with the bookmarks that point into them."""
    reader = PdfReader(DATA / "d2l-vn.pdf")
    first, last = TEXTBOOK_PAGES
    writer = PdfWriter()
    for page in reader.pages[first - 1 : last]:
        writer.add_page(page)

    def copy(items: list[Any], parent: Any) -> None:
        added = parent
        for item in items:
            if isinstance(item, list):
                copy(item, added)
                continue
            number = reader.get_destination_page_number(item)
            added = parent
            if number is not None and first - 1 <= number < last:
                added = writer.add_outline_item(
                    title=item.title, page_number=number - first + 1, parent=parent
                )

    copy(reader.outline, None)
    writer.add_metadata({"/Title": "Đắm mình vào Học sâu"})
    out = DATA / "textbook-vi.pdf"
    with out.open("wb") as f:
        writer.write(f)
    return out


def main() -> None:
    pdfmetrics.registerFont(TTFont("Body", str(FONT)))
    outputs = [
        textbook(),
        typeset("novel", "Tắt đèn", novel(), 0),
        typeset("customs", "Việt Nam phong tục", customs(), 1),
        typeset("law", "Bộ luật Dân sự 2015", law(), 1),
        DATA / "ip.pdf",
    ]
    for path in outputs:
        data = path.read_bytes()
        print(f"{path.name}: {len(data):,} bytes, sha256 {hashlib.sha256(data).hexdigest()}")


if __name__ == "__main__":
    main()
