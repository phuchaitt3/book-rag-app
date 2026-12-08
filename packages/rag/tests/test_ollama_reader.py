import base64
import io
from email.message import Message
from typing import Any
from urllib.error import HTTPError, URLError

import pytest
from PIL import Image
from test_parsing_chunking import _mixed_pdf

from book_rag.reading import OllamaPageReader, PageReadError, render_pages
from book_rag.reading.ollama import OPTIONS, PROMPT, ppm_to_png

PPM = b"P6 2 1 255\n" + bytes([255, 0, 0, 0, 0, 255])


def _reader(reply: dict[str, Any] | Exception) -> OllamaPageReader:
    def post(url: str, payload: dict[str, Any], timeout: float) -> dict[str, Any]:
        if isinstance(reply, Exception):
            raise reply
        return reply

    return OllamaPageReader(post=post)


def _http_error(code: int) -> HTTPError:
    return HTTPError("http://x", code, "nope", Message(), None)


def test_ppm_to_png_keeps_the_pixels_of_a_rendered_page() -> None:
    page = next(render_pages(_mixed_pdf(["text"]), [1], dpi=36))
    assert page.image is not None
    with (
        Image.open(io.BytesIO(page.image)) as ppm,
        Image.open(io.BytesIO(ppm_to_png(page.image))) as png,
    ):
        assert png.format == "PNG" and png.size == ppm.size
        assert png.tobytes() == ppm.tobytes()


def test_ppm_to_png_refuses_a_short_image() -> None:
    with pytest.raises(PageReadError):
        ppm_to_png(PPM[:-1])


def test_read_sends_the_page_with_the_screened_settings() -> None:
    sent: list[tuple[str, dict[str, Any], float]] = []

    def post(url: str, payload: dict[str, Any], timeout: float) -> dict[str, Any]:
        sent.append((url, payload, timeout))
        return {"message": {"content": "  Chữ trên trang \n"}, "done_reason": "stop"}

    reader = OllamaPageReader("some-model", "http://host:1/", 5.0, post)
    assert reader.read(PPM) == "Chữ trên trang"
    url, payload, timeout = sent[0]
    assert (url, timeout) == ("http://host:1/api/chat", 5.0)
    assert payload["model"] == "some-model" and payload["options"] == OPTIONS
    assert payload["think"] is False and payload["stream"] is False
    message = payload["messages"][0]
    assert message["content"] == PROMPT
    assert base64.b64decode(message["images"][0]) == ppm_to_png(PPM)
    assert reader.version == "some-model/vi-1@300dpi"


@pytest.mark.parametrize(
    "reply",
    [
        TimeoutError("timed out"),
        _http_error(400),
        {"message": {"content": "cut"}, "done_reason": "length"},
    ],
)
def test_a_bad_page_is_a_page_read_error(reply: dict[str, Any] | Exception) -> None:
    with pytest.raises(PageReadError):
        _reader(reply).read(PPM)


def test_a_missing_model_says_how_to_pull_it() -> None:
    with pytest.raises(RuntimeError, match=r"ollama pull qwen3\.5:0\.8b"):
        _reader(_http_error(404)).read(PPM)


@pytest.mark.parametrize(
    "error",
    [
        URLError(ConnectionRefusedError()),
        URLError(TimeoutError()),  # the connection itself timed out
        ConnectionResetError(),
        _http_error(429),
        _http_error(500),
    ],
)
def test_server_trouble_passes_through_for_the_job_to_retry(error: Exception) -> None:
    with pytest.raises(type(error)) as caught:
        _reader(error).read(PPM)
    assert caught.value is error
