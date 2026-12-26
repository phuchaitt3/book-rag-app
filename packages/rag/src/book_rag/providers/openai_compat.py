"""Chat model behind an OpenAI-compatible server (llama.cpp `llama-server`, vLLM, hosted APIs).

Calls `POST {base_url}/v1/chat/completions` with `stream: true` and reads the server-sent events
(standard library only, no new dependencies). It serves a quantized GGUF file through llama.cpp
the same way the Ollama adapter serves a model through Ollama (ADR 0003, #245).
"""

from __future__ import annotations

import asyncio
import json
import urllib.request
from collections.abc import AsyncIterator, Callable, Iterator, Sequence
from typing import Any

from book_rag.providers.base import Message

# Posts a JSON payload and yields the raw lines of the response body.
LinePostFn = Callable[[str, dict[str, Any], dict[str, str]], Iterator[bytes]]

# Groq's network refuses Python's own name ("Python-urllib/3.12") with 403, "error code: 1010",
# before it looks at the key (seen 2026-12-26, #23).
USER_AGENT = "book-rag-app"


def http_post_lines(url: str, payload: dict[str, Any], headers: dict[str, str]) -> Iterator[bytes]:
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", "User-Agent": USER_AGENT, **headers},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=300) as response:
        yield from response


def parse_sse_pieces(lines: Iterator[bytes]) -> Iterator[str]:
    """Yield the text of each `data:` event of a chat-completions stream until `[DONE]`."""
    for raw in lines:
        line = raw.decode("utf-8", errors="replace").strip()
        if not line.startswith("data:"):
            continue
        data = line[len("data:") :].strip()
        if data == "[DONE]":
            return
        event = json.loads(data)
        for choice in event.get("choices", []):
            piece = (choice.get("delta") or {}).get("content")
            if piece:
                yield piece


class OpenAICompatLLM:
    def __init__(
        self,
        model: str,
        base_url: str = "http://127.0.0.1:8080",
        api_key: str = "",
        reasoning_effort: str = "",
        post: LinePostFn = http_post_lines,
    ) -> None:
        self._model = model
        self._url = f"{base_url.rstrip('/')}/v1/chat/completions"
        self._headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        # Only for models that think before they answer: how much. The thinking counts toward
        # `max_tokens` below. Not sent when empty, because servers refuse it for other models.
        self._reasoning = {"reasoning_effort": reasoning_effort} if reasoning_effort else {}
        self._post = post

    async def stream(self, messages: Sequence[Message]) -> AsyncIterator[str]:
        payload = {
            "model": self._model,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "stream": True,
            # As the Ollama adapter; the context size is a setting of the server here. top_k and
            # the repetition penalty are not in the OpenAI API and are not sent; vLLM takes
            # them from the model's generation_config.json by itself. Per model: #391.
            "temperature": 0.7,
            "top_p": 0.8,
            "max_tokens": 512,
            **self._reasoning,
        }
        pieces = parse_sse_pieces(self._post(self._url, payload, self._headers))
        sentinel = object()
        while (piece := await asyncio.to_thread(next, pieces, sentinel)) is not sentinel:
            assert isinstance(piece, str)
            yield piece
