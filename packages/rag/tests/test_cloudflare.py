import io
import urllib.error
import urllib.request
from collections.abc import Sequence
from email.message import Message as Headers
from typing import Any

import pytest

from book_rag.providers import CloudflareEmbedder, Embedder, FallbackEmbedder
from book_rag.providers.cloudflare import PAUSE_S, HostedEmbedderError


class Counting:
    """An embedder that notes what it was asked, and fails while `broken`."""

    dimension = 1

    def __init__(self, value: float) -> None:
        self.value = value
        self.broken = False
        self.asked: list[list[str]] = []

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        self.asked.append(list(texts))
        if self.broken:
            raise HostedEmbedderError("down")
        return [[self.value] for _ in texts]


async def test_the_request_and_the_reply() -> None:
    seen: list[Any] = []

    def post(url: str, payload: dict[str, Any], headers: dict[str, str]) -> Any:
        seen.append((url, payload, headers))
        return {"result": {"data": [[1.0], [2.0]]}}

    embedder = CloudflareEmbedder("acc", "key", 1, post)
    assert isinstance(embedder, Embedder)
    assert await embedder.embed([]) == []
    assert await embedder.embed(["a", "b"]) == [[1.0], [2.0]]
    url = "https://api.cloudflare.com/client/v4/accounts/acc/ai/run/@cf/baai/bge-m3"
    assert seen == [(url, {"text": ["a", "b"]}, {"Authorization": "Bearer key"})]


@pytest.mark.parametrize("reply", [{"result": {"data": [[1.0, 2.0]]}}, {"result": None}, []])
async def test_a_reply_without_the_right_vectors_is_a_failure(reply: Any) -> None:
    with pytest.raises(HostedEmbedderError):
        await CloudflareEmbedder("acc", "key", 1, lambda *_: reply).embed(["a"])


def test_a_missing_key_is_told_at_the_start() -> None:
    with pytest.raises(ValueError, match="CLOUDFLARE_API_TOKEN"):
        CloudflareEmbedder("acc", "", 1)


@pytest.mark.parametrize(
    ("failure", "told"),
    [
        (
            urllib.error.HTTPError(
                "https://x/acc",
                429,
                "",
                Headers(),
                io.BytesIO(b'{"errors": [{"code": 3036, "message": "acc"}]}'),
            ),
            r"status 429, codes \[3036\]",
        ),
        (
            urllib.error.HTTPError("https://x/acc", 502, "", Headers(), io.BytesIO(b"<html>")),
            "status 502, no error code",
        ),
        (TimeoutError("acc"), "no usable reply: TimeoutError"),
        (urllib.error.URLError("acc"), "no usable reply: URLError"),
    ],
)
async def test_a_failure_names_neither_key_nor_account(
    monkeypatch: pytest.MonkeyPatch, failure: Exception, told: str
) -> None:
    def urlopen(*_: Any, **__: Any) -> Any:
        raise failure

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    with pytest.raises(HostedEmbedderError, match=told) as raised:
        await CloudflareEmbedder("acc", "key", 1).embed(["a"])
    assert "acc" not in str(raised.value) and "key" not in str(raised.value)


async def test_the_local_model_stands_in_and_the_service_is_asked_again_after_the_pause() -> None:
    now = 0.0
    worked: list[bool] = []

    async def report(value: bool) -> None:
        worked.append(value)

    hosted, local = Counting(1.0), Counting(2.0)
    embedder = FallbackEmbedder(hosted, local, report, clock=lambda: now)
    assert isinstance(embedder, Embedder)
    assert await embedder.embed(["a", "b"]) == [[1.0], [1.0]]
    assert local.asked == []

    hosted.broken = True
    assert await embedder.embed(["a", "b"]) == [[2.0], [2.0]]
    assert local.asked == [["a"], ["b"]]  # one text at a time (ADR 0017)

    hosted.broken = False
    now = PAUSE_S - 1
    assert await embedder.embed(["c"]) == [[2.0]]
    assert len(hosted.asked) == 2  # not asked during the pause
    now = PAUSE_S
    assert await embedder.embed(["c"]) == [[1.0]]
    assert worked == [True, False, True]  # one report for each request to the service
