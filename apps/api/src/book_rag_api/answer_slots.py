"""At most `limit` answers in progress at once; the rest wait a moment or are refused (ADR 0015).

A question takes a place before any other work and gives it back when its answer has ended.
`AnswerSlots` counts in this process. `SharedAnswerSlots` counts in Redis, because all API copies
send their questions to the same model server (#408). While Redis does not answer, each copy
counts its own answers: a limit that is too loose for a while is better than a chat that stops.
"""

import asyncio
import logging
import time
import uuid
from contextlib import suppress
from typing import Any, Literal

from fastapi.responses import StreamingResponse
from redis.asyncio import Redis
from redis.exceptions import RedisError
from starlette.types import Receive, Scope, Send

from book_rag_api.metrics import Metrics
from book_rag_api.rate_limit import short_timeout_redis

log = logging.getLogger(__name__)

# How often a waiting question looks for a free place. Few may wait, so this is little work.
POLL_S = 0.1
# What a refused client is told to wait. The app does not know when a place comes free.
RETRY_AFTER_S = 5
# A place in Redis is a lease. A copy renews the leases of its running answers; when it crashes,
# its places come back once they run out.
LEASE_S = 15.0

Outcome = Literal["at_once", "after_wait", "refused_at_once", "refused_after_wait"]

# One sorted set: a member per answer, scored with the time its lease runs out, by the Redis
# server's clock. A script runs as one step, so two copies cannot both take the last place.
TAKE = """
local t = redis.call('TIME')
local now = t[1] * 1000 + math.floor(t[2] / 1000)
local limit, lease = tonumber(ARGV[1]), tonumber(ARGV[2])
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', now)
if redis.call('ZCARD', KEYS[1]) >= limit then return 0 end
redis.call('ZADD', KEYS[1], now + lease, ARGV[3])
redis.call('PEXPIRE', KEYS[1], lease)
return 1
"""
# Also adds a member that is missing: after a Redis restart, or an answer admitted while Redis was
# down, the shared count is right again at the next renewal.
RENEW = """
local t = redis.call('TIME')
local now = t[1] * 1000 + math.floor(t[2] / 1000)
local lease = tonumber(ARGV[1])
for i = 2, #ARGV do redis.call('ZADD', KEYS[1], now + lease, ARGV[i]) end
redis.call('PEXPIRE', KEYS[1], lease)
return 1
"""


class AnswerSlots:
    def __init__(
        self, limit: int, wait: float, max_waiting: int, metrics: Metrics | None = None
    ) -> None:
        self.limit = limit
        self._wait = wait
        self._max_waiting = max_waiting
        self._metrics = metrics
        self._waiting = 0
        self._held: set[str] = set()  # this process's own answers

    async def take(self) -> str | None:
        """A place for one answer, or None when the question is refused."""
        place = uuid.uuid4().hex
        if self.limit <= 0:
            self._held.add(place)
            return place
        # Newcomers do not overtake the questions already waiting in this process.
        if self._waiting == 0 and await self._admit(place):
            return self._took(place, "at_once")
        if self._wait <= 0 or self._waiting >= self._max_waiting:
            self._count("refused_at_once")
            return None
        self._waiting += 1
        try:
            until = time.monotonic() + self._wait
            while (left := until - time.monotonic()) > 0:
                await asyncio.sleep(min(POLL_S, left))
                if await self._admit(place):
                    return self._took(place, "after_wait")
        finally:
            self._waiting -= 1
        self._count("refused_after_wait")
        return None

    def give_back(self, place: str) -> None:
        """Never waits, so a cancelled request can call it in a `finally`. Safe to call twice."""
        self._held.discard(place)

    async def aclose(self) -> None:
        pass

    @property
    def in_progress(self) -> int:
        """Answers in progress in this process."""
        return len(self._held)

    async def _admit(self, place: str) -> bool:
        if len(self._held) >= self.limit:
            return False
        self._held.add(place)
        return True

    def _took(self, place: str, outcome: Outcome) -> str:
        self._count(outcome)
        return place

    def _count(self, outcome: Outcome) -> None:
        if self._metrics is not None:
            self._metrics.answer_place(outcome)


class SharedAnswerSlots(AnswerSlots):
    def __init__(
        self,
        redis: Redis,
        name: str,
        limit: int,
        wait: float,
        max_waiting: int,
        metrics: Metrics | None = None,
        lease: float = LEASE_S,
    ) -> None:
        super().__init__(limit, wait, max_waiting, metrics)
        self._redis = redis
        self._key = f"slots:{name}"
        self._lease_ms = int(lease * 1000)
        self._take_script = redis.register_script(TAKE)
        self._renew_script = redis.register_script(RENEW)
        self._down = False
        self._renewer: asyncio.Task[None] | None = None
        self._releases: set[asyncio.Task[None]] = set()

    def give_back(self, place: str) -> None:
        if place not in self._held:
            return
        super().give_back(place)
        if self.limit > 0:
            self._release(place)

    async def aclose(self) -> None:
        if self._renewer is not None:
            self._renewer.cancel()
            with suppress(asyncio.CancelledError):
                await self._renewer
        for place in list(self._held):
            self.give_back(place)
        await asyncio.gather(*self._releases)
        await self._redis.aclose()

    async def _admit(self, place: str) -> bool:
        if self._renewer is None:
            self._renewer = asyncio.create_task(self._keep_leases())
        try:
            taken = await self._take_script(
                keys=[self._key], args=[self.limit, self._lease_ms, place]
            )
        except asyncio.CancelledError:
            self._release(place)  # Redis may already have given the place
            raise
        except (RedisError, OSError, TimeoutError) as error:
            self._redis_down(error)
            return await super()._admit(place)
        self._redis_up()
        if taken:
            self._held.add(place)
        return bool(taken)

    async def _keep_leases(self) -> None:
        while True:
            await asyncio.sleep(self._lease_ms / 3000)
            places = list(self._held)
            if not places:
                continue
            try:
                await self._renew_script(keys=[self._key], args=[self._lease_ms, *places])
            except (RedisError, OSError, TimeoutError) as error:
                self._redis_down(error)
                continue
            self._redis_up()
            for place in places:
                if place not in self._held:  # ended during the renewal, which put it back
                    self._release(place)

    def _release(self, place: str) -> None:
        """Remove the place from Redis in a task of its own, which a cancelled request leaves be."""
        task = asyncio.create_task(self._remove(place))
        self._releases.add(task)
        task.add_done_callback(self._releases.discard)

    async def _remove(self, place: str) -> None:
        with suppress(RedisError, OSError, TimeoutError):  # then the lease runs out by itself
            await self._redis.zrem(self._key, place)

    def _redis_down(self, error: Exception) -> None:
        if not self._down:
            log.warning("answer limit: Redis is down, each API copy counts alone: %r", error)
        self._down = True

    def _redis_up(self) -> None:
        if self._down:
            log.info("answer limit: Redis answers again, the limit is shared")
        self._down = False


class PlaceResponse(StreamingResponse):
    """A streamed answer that gives its place back when it ends, however it ends.

    Not done in the stream itself: when the client leaves before the first event, the generator
    never starts, so a `finally` inside it would never run.
    """

    def __init__(self, content: Any, slots: AnswerSlots, place: str, **kwargs: Any) -> None:
        super().__init__(content, **kwargs)
        self._slots = slots
        self._place = place

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            self._slots.give_back(self._place)


def build_answer_slots(
    redis_url: str | None,
    limit: int,
    wait: float,
    max_waiting: int,
    metrics: Metrics | None = None,
    lease: float = LEASE_S,
) -> AnswerSlots:
    """The shared count when a Redis is configured, else the one in this process."""
    if not redis_url or limit <= 0:
        return AnswerSlots(limit, wait, max_waiting, metrics)
    redis = short_timeout_redis(redis_url)
    return SharedAnswerSlots(redis, "answers", limit, wait, max_waiting, metrics, lease)
