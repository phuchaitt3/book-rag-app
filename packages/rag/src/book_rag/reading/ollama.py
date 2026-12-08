"""A vision model served by Ollama as a page reader (standard library only, #366).

Opt-in: docs/benchmarks/page-readers.md gives each reader's measured performance. The prompt and
the options are the ones of the #366 screen; the screen read the page set's JPEGs, while the app
sends its own rendering, so the screen's figures are not this reader's figures in the app.
"""

from __future__ import annotations

import base64
import json
import struct
import urllib.request
import zlib
from collections.abc import Callable
from typing import Any
from urllib.error import HTTPError

from book_rag.reading.base import RENDER_DPI, PageReadError

DEFAULT_MODEL = "qwen3.5:0.8b"
PROMPT = (
    "Chép lại nguyên văn toàn bộ chữ trên trang này theo thứ tự đọc. Giữ đúng chính tả và dấu "
    "như trong ảnh. Chỉ in ra bản chép, không thêm gì."
)
PROMPT_ID = "vi-1"  # change it with PROMPT or OPTIONS, so stored pages are read again
OPTIONS = {"temperature": 0, "num_predict": 3000, "num_ctx": 8192}

# Posts a JSON payload and returns the decoded JSON reply.
PostJson = Callable[[str, dict[str, Any], float], dict[str, Any]]


def post_json(url: str, payload: dict[str, Any], timeout: float) -> dict[str, Any]:
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        reply: dict[str, Any] = json.loads(response.read())
    return reply


def _chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def ppm_to_png(image: bytes) -> bytes:
    """The 8-bit RGB PPM of `render_pages` as a PNG, which Ollama accepts."""
    header, pixels = image.split(b"\n", 1)
    magic, width_text, height_text, maximum = header.split()
    width, height = int(width_text), int(height_text)
    if magic != b"P6" or maximum != b"255" or len(pixels) != width * height * 3:
        raise PageReadError("page image is not an 8-bit RGB PPM")
    stride = width * 3
    # Each PNG row starts with its filter type; 0 is "none".
    rows = b"".join(b"\0" + pixels[y * stride : (y + 1) * stride] for y in range(height))
    return (
        b"\x89PNG\r\n\x1a\n"
        + _chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + _chunk(b"IDAT", zlib.compress(rows, 1))  # fast: it only crosses to a local server
        + _chunk(b"IEND", b"")
    )


class OllamaPageReader:
    """Asks an Ollama vision model to transcribe a page image.

    A timeout, a reply cut at the token limit or a rejected request raises `PageReadError` (that
    page is skipped). A missing model raises `RuntimeError` (a setup error that fails the job). An
    unreachable server, a 429 or a 5xx passes through, so the job is retried.
    """

    name = "ollama"

    def __init__(
        self,
        model: str = DEFAULT_MODEL,
        base_url: str = "http://127.0.0.1:11434",
        timeout: float = 300.0,
        post: PostJson = post_json,
    ) -> None:
        self.model = model
        self.timeout = timeout
        self.version = f"{model}/{PROMPT_ID}@{RENDER_DPI}dpi"
        self._url = f"{base_url.rstrip('/')}/api/chat"
        self._post = post

    def read(self, image: bytes) -> str:
        message = {
            "role": "user",
            "content": PROMPT,
            "images": [base64.b64encode(ppm_to_png(image)).decode("ascii")],
        }
        payload = {
            "model": self.model,
            "messages": [message],
            "options": OPTIONS,
            "think": False,
            "stream": False,
        }
        try:
            reply = self._post(self._url, payload, self.timeout)
        except TimeoutError as exc:  # no reply in time; a failed connection is a URLError
            raise PageReadError(f"ollama timed out after {self.timeout:g}s") from exc
        except HTTPError as exc:
            if exc.code == 404:
                raise RuntimeError(
                    f"ollama has no model {self.model!r} at {self._url} "
                    f"(run: ollama pull {self.model})"
                ) from exc
            if exc.code == 429 or exc.code >= 500:
                raise
            raise PageReadError(f"ollama refused the page: HTTP {exc.code}") from exc
        if reply.get("done_reason") == "length":
            raise PageReadError(f"ollama stopped at {OPTIONS['num_predict']} output tokens")
        return str(reply["message"]["content"]).strip()
