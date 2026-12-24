"""A per-key sliding-window rate limiter: at most `limit` requests in any `window` seconds.

`RateLimiter` counts in this process's memory, so N API copies let through N times the limit.
`SharedRateLimiter` counts in Redis, so all copies share one limit (#399). When Redis does not
answer it falls back to counting in this process: a limit that is too loose for a while is better
than a chat that stops because the counter is down.
"""

import logging
import time
import uuid
from collections import deque
from collections.abc import Callable
from typing import Protocol

from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff
from redis.exceptions import RedisError

log = logging.getLogger(__name__)

# How long a chat request may wait for Redis before this process counts on its own.
REDIS_TIMEOUT_S = 0.25

# One key holds a sorted set: a member per allowed request, scored with its time in milliseconds.
# Redis runs a script as one step, so two copies cannot both take the last place, and the time is
# the Redis server's, so the copies' clocks do not matter. Returns 0 if allowed, else the wait.
TAKE = """
local t = redis.call('TIME')
local now = t[1] * 1000 + math.floor(t[2] / 1000)
local limit, window = tonumber(ARGV[1]), tonumber(ARGV[2])
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', now - window)
if redis.call('ZCARD', KEYS[1]) >= limit then
  local oldest = redis.call('ZRANGE', KEYS[1], 0, 0, 'WITHSCORES')
  return math.max(1, oldest[2] + window - now)
end
redis.call('ZADD', KEYS[1], now, ARGV[3])
redis.call('PEXPIRE', KEYS[1], window)
return 0
"""


class Limiter(Protocol):
    async def check(self, key: str) -> float | None:
        """Record a request. Return None if allowed, else the seconds until one would be."""

    async def aclose(self) -> None: ...


class RateLimiter:
    def __init__(
        self, limit: int, window: float, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self.limit = limit
        self.window = window
        self._clock = clock
        self._hits: dict[str, deque[float]] = {}

    async def check(self, key: str) -> float | None:
        if self.limit <= 0:
            return None
        now = self._clock()
        if len(self._hits) > 10_000:
            self._forget_idle(now)
        hits = self._hits.setdefault(key, deque())
        while hits and now - hits[0] >= self.window:
            hits.popleft()
        if len(hits) >= self.limit:
            return self.window - (now - hits[0])
        hits.append(now)
        return None

    async def aclose(self) -> None:
        pass

    def _forget_idle(self, now: float) -> None:
        for key in [k for k, h in self._hits.items() if not h or now - h[-1] >= self.window]:
            del self._hits[key]


class SharedRateLimiter:
    def __init__(self, redis: Redis, name: str, limit: int, window: float) -> None:
        self.limit = limit
        self.window = window
        self._redis = redis
        self._name = name
        self._take = redis.register_script(TAKE)
        self._local = RateLimiter(limit, window)
        self._down = False

    async def check(self, key: str) -> float | None:
        if self.limit <= 0:
            return None
        try:
            wait_ms = await self._take(
                keys=[f"limit:{self._name}:{key}"],
                args=[self.limit, int(self.window * 1000), uuid.uuid4().hex],
            )
        except (RedisError, OSError, TimeoutError) as error:
            if not self._down:
                log.warning("rate limit: Redis is down, each API copy counts alone: %r", error)
            self._down = True
            return await self._local.check(key)
        if self._down:
            log.info("rate limit: Redis answers again, the limit is shared")
            self._down = False
        return int(wait_ms) / 1000 if wait_ms else None

    async def aclose(self) -> None:
        await self._redis.aclose()


def short_timeout_redis(url: str) -> Redis:
    """A client that gives up quickly, so that a Redis that hangs does not hold up the chat."""
    return Redis.from_url(
        url,
        socket_timeout=REDIS_TIMEOUT_S,
        socket_connect_timeout=REDIS_TIMEOUT_S,
        retry=Retry(NoBackoff(), 0),
    )


def build_limiter(redis_url: str | None, name: str, limit: int, window: float) -> Limiter:
    """The shared limiter when a Redis is configured, else the one in this process."""
    if not redis_url:
        return RateLimiter(limit, window)
    return SharedRateLimiter(short_timeout_redis(redis_url), name, limit, window)
