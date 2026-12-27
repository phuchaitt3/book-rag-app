"""Whether the local embedding model is standing in for the hosted one (ADR 0021).

Every API and worker process asks the hosted service by itself. They share one number in Redis, the
requests that failed since the last one that worked, and the API shows it at `/metrics`.
"""

import logging

from redis.asyncio import Redis

from book_rag.providers.cloudflare import Report
from book_rag_api.rate_limit import short_timeout_redis

FAILURES_KEY = "embedder:hosted:failures"

log = logging.getLogger(__name__)


def stand_in_report(redis_url: str | None) -> Report | None:
    """What the embedder calls after each request to the hosted service."""
    if not redis_url:
        return None

    async def report(worked: bool) -> None:
        # A new connection each time: the worker makes its embedder before it splits into processes,
        # and an open one belongs to a single process and event loop.
        try:
            async with short_timeout_redis(redis_url) as redis:
                await (redis.delete(FAILURES_KEY) if worked else redis.incr(FAILURES_KEY))
        except Exception:  # a report is never worth a failed question or book
            log.warning("could not report on the hosted embedder", exc_info=True)

    return report


async def read_failures(redis: Redis) -> int:
    return int(await redis.get(FAILURES_KEY) or 0)
