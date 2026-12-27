"""Embeddings from Cloudflare Workers AI, with the local model as a stand-in (#23, ADR 0021).

The hosted `bge-m3` gives vectors that can be searched together with those of the local one
(docs/benchmarks/embedding-servers.md, "Same answers"). That is what allows a stand-in: one book may
hold vectors of both.
"""

from __future__ import annotations

import asyncio
import http.client
import json
import logging
import time
import urllib.error
import urllib.request
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

from book_rag.providers.base import Embedder

log = logging.getLogger(__name__)

MODEL = "@cf/baai/bge-m3"
# Seconds for one request. A question has 20 s for its whole search (`retrieval_timeout`), and the
# local model must still fit in after a request that hangs.
TIMEOUT_S = 8.0
# After a failure the service is left alone this long, so a day without free amount does not cost
# every question and every passage a failing request first.
PAUSE_S = 60.0

PostFn = Callable[[str, dict[str, Any], dict[str, str]], Any]
# Told after each request to the hosted service whether it worked. It must not raise.
Report = Callable[[bool], Awaitable[None]]


class HostedEmbedderError(Exception):
    """The hosted service gave no vectors. The message names neither the key nor the account."""


def http_post(url: str, payload: dict[str, Any], headers: dict[str, str]) -> Any:
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        # Python's own name is refused by some networks (seen at Groq, openai_compat.py).
        headers={"Content-Type": "application/json", "User-Agent": "book-rag-app", **headers},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_S) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as error:
        with error:
            raise HostedEmbedderError(f"status {error.code}, {_codes(error)}") from None
    except (OSError, http.client.HTTPException, ValueError) as error:
        raise HostedEmbedderError(f"no usable reply: {type(error).__name__}") from None


def _codes(error: urllib.error.HTTPError) -> str:
    """Cloudflare's own error codes; 3036 is "the free amount of the day is used up"."""
    try:
        return f"codes {[e['code'] for e in json.loads(error.read())['errors']]}"
    except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError):
        return "no error code"


class CloudflareEmbedder:
    def __init__(
        self,
        account_id: str,
        api_token: str,
        dimension: int,
        post: PostFn = http_post,
    ) -> None:
        if not account_id or not api_token:
            raise ValueError("set CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN")
        self._url = f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run/{MODEL}"
        self._headers = {"Authorization": f"Bearer {api_token}"}
        self._dimension = dimension
        self._post = post

    @property
    def dimension(self) -> int:
        return self._dimension

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        reply = await asyncio.to_thread(self._post, self._url, {"text": list(texts)}, self._headers)
        try:
            vectors: list[list[float]] = reply["result"]["data"]
            whole = len(vectors) == len(texts) and all(len(v) == self._dimension for v in vectors)
        except (KeyError, TypeError):
            whole = False
        if not whole:
            raise HostedEmbedderError(f"not {len(texts)} vectors of dimension {self._dimension}")
        return vectors


class FallbackEmbedder:
    """Asks `hosted`; when that fails, `local` answers, and goes on answering for `PAUSE_S`.

    Both must give vectors that can be searched together.
    """

    def __init__(
        self,
        hosted: Embedder,
        local: Embedder,
        report: Report | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if hosted.dimension != local.dimension:
            raise ValueError("the hosted and the local embedder differ in dimension")
        self._hosted = hosted
        self._local = local
        self._report = report
        self._clock = clock
        self._paused_until = float("-inf")

    @property
    def dimension(self) -> int:
        return self._local.dimension

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        if self._clock() >= self._paused_until:
            try:
                vectors = await self._hosted.embed(texts)
            except HostedEmbedderError as error:
                self._paused_until = self._clock() + PAUSE_S
                log.warning(
                    "hosted embedder failed (%s); the local model is used for %.0f s",
                    error,
                    PAUSE_S,
                )
                await self._tell(False)
            else:
                await self._tell(True)
                return vectors
        # One text at a time: a question waits for the whole local request in front of it
        # (ADR 0017), and a batch meant for the hosted service is large.
        return [vector for text in texts for vector in await self._local.embed([text])]

    async def _tell(self, worked: bool) -> None:
        if self._report is not None:
            await self._report(worked)
