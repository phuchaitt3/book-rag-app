"""PDFium is not thread-safe, so no two threads may be inside it at once (#467)."""

import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pypdfium2 as pdfium
import pytest
from test_parsing_chunking import _mixed_pdf

from book_rag.parsing import parse_pdf
from book_rag.pdfium_lock import PDFIUM_LOCK
from book_rag.reading import render_pages


class Inside:
    """Counts the threads that are inside the wrapped PDFium calls."""

    def __init__(self) -> None:
        self.threads: list[int] = []
        self.most = 0
        self.calls = 0

    def wrap(self, original: Callable[..., Any]) -> Callable[..., Any]:
        def call(*args: Any, **kwargs: Any) -> Any:
            self.threads.append(threading.get_ident())
            self.most = max(self.most, len(set(self.threads)))
            self.calls += 1
            time.sleep(0.002)  # long enough for another thread to come in, if it can
            try:
                return original(*args, **kwargs)
            finally:
                self.threads.remove(threading.get_ident())

        return call


def test_parsing_and_rendering_in_several_threads_never_overlap(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pdf = _mixed_pdf(["text", "scan", "text"])
    parsed_alone = parse_pdf(pdf)
    rendered_alone = list(render_pages(pdf, [1, 2, 3], dpi=36))
    inside = Inside()
    for owner, name in [
        (pdfium.PdfDocument, "__init__"),
        (pdfium.PdfDocument, "close"),
        (pdfium.PdfDocument, "get_page"),
        (pdfium.PdfPage, "get_textpage"),
        (pdfium.PdfPage, "render"),
        (pdfium.PdfPage, "close"),
        (pdfium.PdfBitmap, "close"),
    ]:
        monkeypatch.setattr(owner, name, inside.wrap(getattr(owner, name)))

    with ThreadPoolExecutor(8) as pool:
        parsed = [pool.submit(parse_pdf, pdf) for _ in range(8)]
        rendered = [
            pool.submit(lambda: list(render_pages(pdf, [1, 2, 3], dpi=36))) for _ in range(8)
        ]
        assert all(f.result() == parsed_alone for f in parsed)
        assert all(f.result() == rendered_alone for f in rendered)
    assert inside.calls > 16  # the wrappers were really in the path
    assert inside.most == 1


def test_the_lock_is_free_while_a_rendered_page_is_being_read() -> None:
    pages = render_pages(_mixed_pdf(["scan", "scan"]), [1, 2], dpi=36)
    next(pages)  # the caller now reads this page (OCR), which may take seconds

    def try_lock() -> bool:
        free = PDFIUM_LOCK.acquire(timeout=5)
        if free:
            PDFIUM_LOCK.release()
        return free

    with ThreadPoolExecutor(1) as pool:
        assert pool.submit(try_lock).result()
    assert next(pages).page == 2
