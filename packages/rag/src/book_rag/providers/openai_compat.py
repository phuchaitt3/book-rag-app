"""Chat model behind an OpenAI-compatible server (llama.cpp `llama-server`, vLLM, hosted APIs).

Calls `POST {base_url}/v1/chat/completions` with `stream: true` and reads the server-sent events
(standard library only, no new dependencies). It serves a quantized GGUF file through llama.cpp
the same way the Ollama adapter serves a model through Ollama (ADR 0003, #245).

A failure is raised as one of the types in `errors.py`. One that may pass is tried again after a
wait, but only before the first piece of the answer: after it, a second try would repeat text the
reader already has (#168).
"""

from __future__ import annotations

import asyncio
import http.client
import json
import logging
import math
import random
import time
import urllib.error
import urllib.request
from collections.abc import AsyncGenerator, AsyncIterator, Callable, Iterator, Mapping, Sequence
from contextlib import aclosing
from typing import Any

from book_rag.providers.base import Message
from book_rag.providers.errors import (
    LLMError,
    LLMLimitReached,
    LLMRefused,
    LLMTimeout,
    LLMUnavailable,
)

log = logging.getLogger(__name__)

# Posts a JSON payload and yields the raw lines of the response body.
LinePostFn = Callable[[str, dict[str, Any], dict[str, str]], Iterator[bytes]]

# Groq's network refuses Python's own name ("Python-urllib/3.12") with 403, "error code: 1010",
# before it looks at the key (seen 2026-12-26, #23).
USER_AGENT = "book-rag-app"

# Qwen2.5's own values, as in the Ollama adapter. Another maker's model needs other ones (#391).
QWEN25_SAMPLING: Mapping[str, Any] = {"temperature": 0.7, "top_p": 0.8}

# Tries per question, the first one included.
MAX_TRIES = 3
# No try starts later than this many seconds after the first. The chat route gives up after 30 s
# without a word (`llm_idle_timeout`), so this leaves 10 s for the first word. Groq's free plan
# allows 8,000 tokens a minute and a question takes about 3,000, so room for one comes back in
# at most about 23 s (calculated): most waits fit, the longest do not. A server that hangs uses
# up the window by itself, so in the app a hang is not tried again.
RETRY_WINDOW_S = 20.0
# Without a `Retry-After`: a random wait of up to 1 s, then up to 2 s.
BACKOFF_S = 1.0
# A limit counted per minute clears within a minute, so a longer wait means a longer limit. Groq
# documents no other way to tell them apart (console.groq.com/docs/rate-limits, read 2026-12-26);
# the minute limit asked for waits of 6 and 12 s (2026-12-27, #168); a used-up day was not seen.
MINUTE_LIMIT_S = 60.0
# 408: request timeout. 498: Groq's "at capacity, try again later".
RETRY_STATUSES = frozenset({408, 429, 498})
# Codes for a used-up budget: OpenAI sends the first with 429, Groq the second with 400.
LIMIT_CODES = frozenset({"insufficient_quota", "blocked_api_access"})


def parse_retry_after(value: str | None) -> float | None:
    """The seconds in a `Retry-After` header; None if missing or not a number (the header may
    also hold a date, which the vendors here do not send)."""
    try:
        seconds = float(value or "")
    except ValueError:
        return None
    return seconds if math.isfinite(seconds) and seconds >= 0 else None


def error_for_status(status: int, body: bytes, retry_after: float | None = None) -> LLMError:
    """The error for a reply whose status is not 200."""
    text = body.decode("utf-8", errors="replace")
    code: object = None
    try:
        detail = json.loads(text)["error"]
        code, text = detail.get("code"), str(detail.get("message", text))
    except (ValueError, KeyError, TypeError, AttributeError):
        pass  # not the OpenAI error shape (a proxy's HTML page, say): keep the raw text
    message = f"answer model replied {status}: {text[:300]}"
    if code in LIMIT_CODES or (
        status == 429 and retry_after is not None and retry_after > MINUTE_LIMIT_S
    ):
        return LLMLimitReached(message, retry_after=retry_after)
    if status in RETRY_STATUSES or status >= 500:
        return LLMUnavailable(message, retry_after=retry_after)
    return LLMRefused(message)


def http_post_lines(url: str, payload: dict[str, Any], headers: dict[str, str]) -> Iterator[bytes]:
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", "User-Agent": USER_AGENT, **headers},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=300) as response:
            yield from response
    except urllib.error.HTTPError as error:
        with error:
            try:
                body = error.read()
            except (OSError, http.client.HTTPException):
                body = b""
            wait = parse_retry_after(error.headers.get("Retry-After"))
        raise error_for_status(error.code, body, wait) from error
    except (OSError, http.client.HTTPException) as error:
        # URLError wraps what went wrong while connecting; later failures arrive as they are.
        cause = error.reason if isinstance(error, urllib.error.URLError) else error
        if isinstance(cause, TimeoutError):
            raise LLMTimeout("answer model did not reply in time") from error
        raise LLMUnavailable(f"no connection to the answer model: {cause!r}") from error


def parse_sse_pieces(lines: Iterator[bytes]) -> Iterator[str]:
    """Yield the text of each `data:` event of a chat-completions stream until `[DONE]`.

    A stream that ends before the model said it had finished raises `LLMUnavailable`, so a cut-off
    answer is never taken for a whole one.
    """
    finished = False
    for raw in lines:
        line = raw.decode("utf-8", errors="replace").strip()
        if not line.startswith("data:"):
            continue
        data = line[len("data:") :].strip()
        if data == "[DONE]":
            return
        event = json.loads(data)
        if event.get("error"):
            # The status was already sent as 200, so the event is all there is to go by.
            detail = event["error"]
            code = detail.get("code") if isinstance(detail, dict) else None
            status = code if isinstance(code, int) else 500
            raise error_for_status(status, data.encode())
        for choice in event.get("choices", []):
            finished = finished or bool(choice.get("finish_reason"))
            piece = (choice.get("delta") or {}).get("content")
            if piece:
                yield piece
    if not finished:
        raise LLMUnavailable("the answer model's stream ended before the answer did")


def retry_wait(error: LLMUnavailable, tries: int) -> float:
    """Seconds to wait after failed try number `tries`. The random part keeps questions that were
    refused together from coming back together."""
    if error.retry_after is not None:
        return error.retry_after + random.uniform(0, BACKOFF_S)
    return random.uniform(0, BACKOFF_S * 2 ** (tries - 1))


class OpenAICompatLLM:
    def __init__(
        self,
        model: str,
        base_url: str = "http://127.0.0.1:8080",
        api_key: str = "",
        reasoning_effort: str = "",
        max_tokens: int = 512,
        post: LinePostFn = http_post_lines,
        sampling: Mapping[str, Any] = QWEN25_SAMPLING,
    ) -> None:
        self._model = model
        self._url = f"{base_url.rstrip('/')}/v1/chat/completions"
        self._headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        # Only for models that think before they answer: how much. The thinking counts toward
        # `max_tokens` below. Not sent when empty, because servers refuse it for other models.
        self._reasoning = {"reasoning_effort": reasoning_effort} if reasoning_effort else {}
        self._max_tokens = max_tokens
        self._post = post
        # Sent as they are: temperature, top_p and whatever else this model's server takes.
        self._sampling = dict(sampling)

    async def stream(self, messages: Sequence[Message]) -> AsyncIterator[str]:
        payload = {
            "model": self._model,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "stream": True,
            # The context size is a setting of the server here. top_k and the repetition penalty
            # are not in the OpenAI API and are not sent; vLLM takes them from the model's
            # generation_config.json by itself.
            **self._sampling,
            "max_tokens": self._max_tokens,
            **self._reasoning,
        }
        started = time.monotonic()
        tries = 0
        while True:
            tries += 1
            answering = False
            try:
                async with aclosing(self._one_try(payload)) as pieces:
                    async for piece in pieces:
                        answering = True
                        yield piece
                return
            except LLMUnavailable as error:
                wait = retry_wait(error, tries)
                late = time.monotonic() - started + wait > RETRY_WINDOW_S
                if answering or late or tries >= MAX_TRIES:
                    raise
                log.warning("%s; try %d of %d in %.1f s", error, tries + 1, MAX_TRIES, wait)
            await asyncio.sleep(wait)

    async def _one_try(self, payload: dict[str, Any]) -> AsyncGenerator[str]:
        pieces = parse_sse_pieces(self._post(self._url, payload, self._headers))
        sentinel = object()
        while (piece := await asyncio.to_thread(next, pieces, sentinel)) is not sentinel:
            assert isinstance(piece, str)
            yield piece
