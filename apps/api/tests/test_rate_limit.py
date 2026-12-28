import asyncio
import logging
from collections.abc import AsyncIterator, Iterator

import pytest
import redis
from testcontainers.community.redis import RedisContainer
from throwaway_db import redis_container as start_redis

from book_rag_api import rate_limit
from book_rag_api.rate_limit import Limiter, RateLimiter, build_limiter


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


async def test_allows_up_to_the_limit_then_says_how_long_to_wait() -> None:
    clock = Clock()
    limiter = RateLimiter(2, window=60, clock=clock)

    assert await limiter.check("a") is None
    clock.now = 10
    assert await limiter.check("a") is None
    assert await limiter.check("a") == 50


async def test_window_slides() -> None:
    clock = Clock()
    limiter = RateLimiter(1, window=60, clock=clock)
    await limiter.check("a")
    clock.now = 61

    assert await limiter.check("a") is None


async def test_keys_are_counted_separately() -> None:
    limiter = RateLimiter(1, window=60)
    await limiter.check("a")

    assert await limiter.check("b") is None


async def test_limit_zero_turns_it_off() -> None:
    limiter = RateLimiter(0, window=60)

    assert [await limiter.check("a") for _ in range(100)] == [None] * 100


# --- the count shared by all API copies (#399) ---


@pytest.fixture(scope="module")
def redis_container() -> Iterator[RedisContainer]:
    with start_redis() as container:
        yield container


@pytest.fixture
def redis_url(redis_container: RedisContainer) -> str:
    host, port = redis_container.get_container_host_ip(), redis_container.get_exposed_port(6379)
    redis.Redis(host=host, port=int(port)).flushall()
    return f"redis://{host}:{port}/0"


@pytest.fixture
async def copies(redis_url: str, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[list[Limiter]]:
    """The limiters of two API copies."""
    # The app gives up on Redis after 0.25 s and then counts per copy. On a busy test machine a
    # healthy Redis can be slower than that, so these tests wait longer (#616).
    monkeypatch.setattr(rate_limit, "REDIS_TIMEOUT_S", 10.0)
    limiters = [build_limiter(redis_url, "chat", 10, window=60) for _ in range(2)]
    yield limiters
    for limiter in limiters:
        await limiter.aclose()


async def test_two_copies_share_one_limit_also_at_the_same_moment(copies: list[Limiter]) -> None:
    waits = await asyncio.gather(*(copies[i % 2].check("a") for i in range(40)))

    assert waits.count(None) == 10
    assert all(0 < wait <= 60 for wait in waits if wait is not None)
    assert await copies[1].check("b") is None


async def test_shared_window_slides_and_leaves_nothing_behind(redis_url: str) -> None:
    limiter = build_limiter(redis_url, "chat", 1, window=0.3)
    assert await limiter.check("a") is None
    wait = await limiter.check("a")
    assert wait is not None
    await asyncio.sleep(wait + 0.05)

    assert await limiter.check("a") is None
    await asyncio.sleep(0.4)
    # Not DBSIZE: it still counts a key that has expired but is not removed yet.
    assert redis.Redis.from_url(redis_url).keys() == []
    await limiter.aclose()


async def test_without_redis_each_copy_counts_alone(caplog: pytest.LogCaptureFixture) -> None:
    limiter = build_limiter("redis://127.0.0.1:1/0", "chat", 2, window=60)
    with caplog.at_level(logging.WARNING):
        waits = [await limiter.check("a") for _ in range(3)]
    await limiter.aclose()

    assert waits[:2] == [None, None]
    assert waits[2] is not None
    assert len(caplog.records) == 1  # said once, not per request


async def test_a_redis_that_hangs_does_not_hold_up_the_chat(
    redis_container: RedisContainer, redis_url: str
) -> None:
    limiter = build_limiter(redis_url, "chat", 2, window=60)
    await limiter.check("a")
    container = redis_container.get_wrapped_container()
    container.pause()
    try:
        assert await asyncio.wait_for(limiter.check("a"), timeout=2) is None
    finally:
        container.unpause()
    # Shared again: another copy sees the count. Redis also ran the request that had timed out, so
    # how many of these two pass is not fixed.
    await limiter.check("a")
    await limiter.check("a")
    other = build_limiter(redis_url, "chat", 2, window=60)
    assert await other.check("a") is not None
    await limiter.aclose()
    await other.aclose()
