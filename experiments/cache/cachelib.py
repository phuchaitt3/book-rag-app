"""The cache rules of PREREG-513.md as code: the key, the time limit and the three stores (#513).

An experiment, not part of the app. `apps/api/tests/test_cache_rules.py` holds one test per rule.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
import unicodedata
from collections import OrderedDict
from collections.abc import AsyncIterator, Mapping, Sequence
from dataclasses import asdict
from typing import Any, Protocol
from uuid import UUID

from redis.asyncio import Redis
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from book_rag.retrieval import RetrievedChunk
from book_rag_api.models import Book, IngestionJob

log = logging.getLogger(__name__)

STORE_TIMEOUT_S = 0.05
LIFETIME_S = 24 * 3600
# What a cached item must carry in its key because a change of it changes the result.
SETTINGS_IN_KEY = {
    "vector": ("embedding_model",),
    "search": ("embedding_model", "reranker", "rerank_depth", "top_k"),
    "answer": (
        "embedding_model",
        "reranker",
        "rerank_depth",
        "top_k",
        "abstain_below",
        "llm_model",
        "prompt",
    ),
}


async def latest_jobs(
    session: AsyncSession, owner: str, book_ids: Sequence[UUID]
) -> dict[UUID, tuple[UUID, str] | None] | None:
    """Each book's latest ingestion job (id, status), or None if the owner lacks one of the books.
    The app reads the same rows on every chat request."""
    found = set(
        await session.scalars(select(Book.id).where(Book.id.in_(book_ids), Book.owner_id == owner))
    )
    if found != set(book_ids):
        return None
    rows = await session.execute(
        select(IngestionJob.book_id, IngestionJob.id, IngestionJob.status)
        .where(IngestionJob.book_id.in_(book_ids))
        .ext(distinct_on(IngestionJob.book_id))
        .order_by(IngestionJob.book_id, IngestionJob.created_at.desc())
    )
    jobs = {book_id: (job_id, status) for book_id, job_id, status in rows}
    return {b: jobs.get(b) for b in book_ids}


def cache_key(
    kind: str,
    *,
    owner: str,
    jobs: Mapping[UUID, tuple[UUID, str] | None],
    settings: Mapping[str, object],
    wording: str,
    has_history: bool = False,
) -> str | None:
    """The key of one item, or None when it must not be cached.

    `wording` is the string really searched for ("vector", "search") or the question ("answer").
    A missing setting raises KeyError: a new setting must not be left out of the key silently.
    """
    if kind == "answer" and has_history:
        return None
    if any(job is not None and job[1] != "succeeded" for job in jobs.values()):
        return None
    # A vector depends on the wording and the model only, not on the books.
    scope = (
        []
        if kind == "vector"
        else sorted([str(b), str(job[0]) if job else ""] for b, job in jobs.items())
    )
    parts = [
        kind,
        owner,
        scope,
        {name: settings[name] for name in SETTINGS_IN_KEY[kind]},
        " ".join(unicodedata.normalize("NFC", wording).split()),
    ]
    digest = hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()
    return f"cache:{kind}:{digest}"


class Store(Protocol):
    async def get(self, key: str) -> bytes | None: ...

    async def set(self, key: str, value: bytes) -> None: ...


class MemoryStore:
    """One process's memory: least recently used out first, because nothing else bounds it."""

    def __init__(self, max_items: int = 10_000) -> None:
        self._items: OrderedDict[str, tuple[float, bytes]] = OrderedDict()
        self._max = max_items

    async def get(self, key: str) -> bytes | None:
        item = self._items.get(key)
        if item is None or item[0] < time.monotonic():
            self._items.pop(key, None)
            return None
        self._items.move_to_end(key)
        return item[1]

    async def set(self, key: str, value: bytes) -> None:
        self._items[key] = (time.monotonic() + LIFETIME_S, value)
        self._items.move_to_end(key)
        if len(self._items) > self._max:
            self._items.popitem(last=False)


class RedisStore:
    def __init__(self, redis: Redis) -> None:
        self._redis = redis

    async def get(self, key: str) -> bytes | None:
        value = await self._redis.get(key)
        return value if isinstance(value, bytes) else None

    async def set(self, key: str, value: bytes) -> None:
        await self._redis.set(key, value, ex=LIFETIME_S)


CREATE_TABLE = """
CREATE UNLOGGED TABLE IF NOT EXISTS cache_items (
    key text PRIMARY KEY, value bytea NOT NULL, expires_at timestamptz NOT NULL
)
"""


class PostgresStore:
    """An unlogged table: a crash of the server empties it, which a cache can stand."""

    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def get(self, key: str) -> bytes | None:
        async with self._engine.connect() as conn:
            value: bytes | None = await conn.scalar(
                text("SELECT value FROM cache_items WHERE key = :k AND expires_at > now()"),
                {"k": key},
            )
            return value

    async def set(self, key: str, value: bytes) -> None:
        async with self._engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO cache_items VALUES (:k, :v, now() + make_interval(secs => :s)) "
                    "ON CONFLICT (key) DO UPDATE "
                    "SET value = excluded.value, expires_at = excluded.expires_at"
                ),
                {"k": key, "v": value, "s": LIFETIME_S},
            )


class BoundedStore:
    """Gives up on a store that is down or slow, so the question is answered without the cache."""

    def __init__(self, store: Store, timeout: float = STORE_TIMEOUT_S) -> None:
        self._store = store
        self._timeout = timeout
        self.failures = 0

    async def get(self, key: str) -> bytes | None:
        try:
            async with asyncio.timeout(self._timeout):
                return await self._store.get(key)
        except Exception as error:
            self._failed("read", error)
            return None

    async def set(self, key: str, value: bytes) -> None:
        try:
            async with asyncio.timeout(self._timeout):
                await self._store.set(key, value)
        except Exception as error:
            self._failed("write", error)

    def _failed(self, what: str, error: Exception) -> None:
        self.failures += 1
        log.warning("cache %s failed; going on without it: %r", what, error)


def pack_chunks(chunks: Sequence[RetrievedChunk]) -> bytes:
    return json.dumps([asdict(c) for c in chunks], default=str, ensure_ascii=False).encode()


def unpack_chunks(value: bytes) -> list[RetrievedChunk]:
    return [
        RetrievedChunk(
            **{
                **row,
                "id": UUID(row["id"]),
                "book_id": UUID(row["book_id"]) if row["book_id"] else None,
            }
        )
        for row in json.loads(value)
    ]


async def stream_and_store(
    events: AsyncIterator[str], store: Store, key: str | None
) -> AsyncIterator[str]:
    """Pass an answer's events through and store them only if the answer came to its `done`.
    An `error` event, a client that leaves or a crash stores nothing."""
    seen: list[str] = []
    async for event in events:
        seen.append(event)
        yield event
    if key is not None and seen and seen[-1].startswith("event: done\n"):
        await store.set(key, json.dumps(seen, ensure_ascii=False).encode())


def unpack_events(value: bytes) -> list[str]:
    events: list[Any] = json.loads(value)
    return [str(e) for e in events]
