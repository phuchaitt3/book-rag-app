"""OpenAICompatLLM against a stub OpenAI-compatible server on a local port (#245, #168)."""

import json
import socket
import threading
import time
import urllib.request
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

import pytest

from book_rag.providers import (
    LLM,
    LLMError,
    LLMLimitReached,
    LLMRefused,
    LLMTimeout,
    LLMUnavailable,
    Message,
    OpenAICompatLLM,
    openai_compat,
)

EVENTS = [
    {"choices": [{"delta": {"role": "assistant"}}]},
    {"choices": [{"delta": {"content": "Xin"}}]},
    {"choices": [{"delta": {"content": " chào"}}]},
    {"choices": [{"delta": {}, "finish_reason": "stop"}]},
]


Reply = tuple[int, dict[str, str], bytes]


class Stub(HTTPServer):
    seen: list[dict[str, Any]]
    replies: list[Reply]  # sent first, one per request; then the normal answer


class Handler(BaseHTTPRequestHandler):
    server: Stub

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.seen.append(
            {
                "path": self.path,
                "auth": self.headers.get("Authorization"),
                "agent": self.headers.get("User-Agent"),
                "body": body,
            }
        )
        if self.path != "/v1/chat/completions":
            self.send_response(404)
            self.end_headers()
            return
        if self.server.replies:
            status, headers, content = self.server.replies.pop(0)
            if status == 0:  # hang up without a reply
                return
            self.send_response(status)
            for name, value in headers.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(content)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for event in EVENTS:
            self.wfile.write(f"data: {json.dumps(event)}\n\n".encode())
        self.wfile.write(b"data: [DONE]\n\n")
        self.wfile.write(b'data: {"choices": [{"delta": {"content": "NEVER"}}]}\n\n')

    def log_message(self, format: str, *args: Any) -> None:
        pass


@pytest.fixture
def stub() -> Iterator[Stub]:
    server = Stub(("127.0.0.1", 0), Handler)
    server.seen = []
    server.replies = []
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()
    thread.join()


async def test_streams_pieces_and_stops_at_done(stub: Stub) -> None:
    llm = OpenAICompatLLM("qwen", f"http://127.0.0.1:{stub.server_port}/", api_key="k")
    assert isinstance(llm, LLM)
    out = [p async for p in llm.stream([Message("system", "s"), Message("user", "hi")])]
    assert out == ["Xin", " chào"]
    request = stub.seen[0]
    assert request["path"] == "/v1/chat/completions"
    assert request["auth"] == "Bearer k"
    assert request["body"]["model"] == "qwen"
    assert request["body"]["stream"] is True
    assert request["body"]["temperature"] == 0.7
    assert request["body"]["top_p"] == 0.8
    assert request["body"]["max_tokens"] == 512
    assert "reasoning_effort" not in request["body"]
    assert request["body"]["messages"] == [
        {"role": "system", "content": "s"},
        {"role": "user", "content": "hi"},
    ]


async def test_no_authorization_header_without_a_key(stub: Stub) -> None:
    llm = OpenAICompatLLM("qwen", f"http://127.0.0.1:{stub.server_port}")
    [p async for p in llm.stream([Message("user", "hi")])]
    assert stub.seen[0]["auth"] is None


async def test_does_not_name_itself_python(stub: Stub) -> None:
    """Groq refuses Python's own client name with 403 before it looks at the key (#23)."""
    llm = OpenAICompatLLM("qwen", f"http://127.0.0.1:{stub.server_port}")
    [p async for p in llm.stream([Message("user", "hi")])]
    assert stub.seen[0]["agent"] == "book-rag-app"


async def test_sends_the_reasoning_effort_when_set(stub: Stub) -> None:
    llm = OpenAICompatLLM("m", f"http://127.0.0.1:{stub.server_port}", reasoning_effort="low")
    [p async for p in llm.stream([Message("user", "hi")])]
    assert stub.seen[0]["body"]["reasoning_effort"] == "low"


async def test_sends_the_answer_length_it_was_given(stub: Stub) -> None:
    llm = OpenAICompatLLM("m", f"http://127.0.0.1:{stub.server_port}", max_tokens=2048)
    [p async for p in llm.stream([Message("user", "hi")])]
    assert stub.seen[0]["body"]["max_tokens"] == 2048


async def test_sends_the_settings_of_the_model_it_was_given(stub: Stub) -> None:
    sampling = {"temperature": 1.0, "top_p": 0.95, "reasoning_format": "parsed"}
    llm = OpenAICompatLLM("m", f"http://127.0.0.1:{stub.server_port}", sampling=sampling)
    [p async for p in llm.stream([Message("user", "hi")])]
    body = stub.seen[0]["body"]
    assert {k: body[k] for k in sampling} == sampling


HANG_UP: Reply = (0, {}, b"")
PIECE = b'data: {"choices": [{"delta": {"content": "Xin"}}]}\n\n'


def refusal(status: int, code: str = "", retry_after: str | None = None) -> Reply:
    body = {"error": {"message": f"told {status}", "type": "some_error", "code": code}}
    headers = {} if retry_after is None else {"Retry-After": retry_after}
    return status, headers, json.dumps(body).encode()


async def ask(stub: Stub) -> list[str]:
    llm = OpenAICompatLLM("m", f"http://127.0.0.1:{stub.server_port}")
    return [p async for p in llm.stream([Message("user", "hi")])]


@pytest.fixture
def no_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(openai_compat, "BACKOFF_S", 0.0)


@pytest.mark.parametrize(
    "reply",
    [
        refusal(429),
        refusal(429, "rate_limit_exceeded", retry_after="0.01"),
        refusal(408),
        refusal(498),
        refusal(500),
        refusal(503),
        (502, {}, b"<html>bad gateway</html>"),
        HANG_UP,
        (200, {}, b""),
        (200, {}, b'data: {"error": {"message": "overloaded", "code": "busy"}}\n\n'),
    ],
)
async def test_tries_again_after_a_failure_that_may_pass(
    stub: Stub, no_backoff: None, reply: Reply
) -> None:
    stub.replies = [reply, reply]
    assert await ask(stub) == ["Xin", " chào"]
    assert len(stub.seen) == 3


async def test_gives_up_after_three_tries(stub: Stub, no_backoff: None) -> None:
    stub.replies = [refusal(503)] * 5
    with pytest.raises(LLMUnavailable, match="replied 503: told 503"):
        await ask(stub)
    assert len(stub.seen) == 3


@pytest.mark.parametrize(
    ("reply", "kind"),
    [
        (refusal(400), LLMRefused),
        (refusal(401, "invalid_api_key"), LLMRefused),
        (refusal(403), LLMRefused),
        (refusal(404), LLMRefused),
        (refusal(413), LLMRefused),
        (refusal(429, "rate_limit_exceeded", retry_after="600"), LLMLimitReached),
        (refusal(429, "insufficient_quota"), LLMLimitReached),
        (refusal(400, "blocked_api_access"), LLMLimitReached),
    ],
)
async def test_does_not_try_again_after_a_final_failure(
    stub: Stub, reply: Reply, kind: type[LLMError]
) -> None:
    stub.replies = [reply]
    with pytest.raises(LLMError) as caught:
        await ask(stub)
    assert type(caught.value) is kind
    assert len(stub.seen) == 1


async def test_waits_as_long_as_the_server_asks(stub: Stub, no_backoff: None) -> None:
    stub.replies = [refusal(429, retry_after="0.3")]
    started = time.monotonic()
    assert await ask(stub) == ["Xin", " chào"]
    # Windows' clock moves in steps of about 0.016 s, so a full wait can read as 0.296 s.
    assert time.monotonic() - started >= 0.28


async def test_does_not_wait_longer_than_the_reader_would(stub: Stub) -> None:
    stub.replies = [refusal(429, retry_after="40")]
    with pytest.raises(LLMUnavailable) as caught:
        await ask(stub)
    assert caught.value.retry_after == 40
    assert len(stub.seen) == 1


async def test_does_not_try_again_once_the_answer_has_begun(stub: Stub, no_backoff: None) -> None:
    stub.replies = [(200, {}, PIECE)]
    llm = OpenAICompatLLM("m", f"http://127.0.0.1:{stub.server_port}")
    out = []
    with pytest.raises(LLMUnavailable, match="ended before the answer did"):
        async for piece in llm.stream([Message("user", "hi")]):
            out.append(piece)
    assert out == ["Xin"]
    assert len(stub.seen) == 1


async def test_a_finish_reason_ends_the_answer_without_done(stub: Stub) -> None:
    end = b'data: {"choices": [{"delta": {}, "finish_reason": "stop"}]}\n\n'
    stub.replies = [(200, {}, PIECE + end)]
    assert await ask(stub) == ["Xin"]


async def test_no_server_is_unavailable(no_backoff: None) -> None:
    with socket.socket() as taken:  # bound but not listening: connections are refused
        taken.bind(("127.0.0.1", 0))
        llm = OpenAICompatLLM("m", f"http://127.0.0.1:{taken.getsockname()[1]}")
        with pytest.raises(LLMUnavailable, match="no connection"):
            _ = [p async for p in llm.stream([Message("user", "hi")])]


def test_a_silent_server_is_a_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    real = urllib.request.urlopen
    monkeypatch.setattr(urllib.request, "urlopen", lambda r, timeout: real(r, timeout=0.2))
    with socket.create_server(("127.0.0.1", 0)) as silent:  # accepts, never replies
        url = f"http://127.0.0.1:{silent.getsockname()[1]}"
        with pytest.raises(LLMTimeout) as caught:
            next(openai_compat.http_post_lines(url, {}, {}))
    assert isinstance(caught.value, TimeoutError)  # the chat route's "took too long"


@pytest.mark.parametrize(
    ("header", "seconds"),
    [
        ("2", 2.0),
        (None, None),
        ("Wed, 21 Oct 2026 07:28:00 GMT", None),
        ("nan", None),
        ("-1", None),
    ],
)
def test_parse_retry_after(header: str | None, seconds: float | None) -> None:
    assert openai_compat.parse_retry_after(header) == seconds
