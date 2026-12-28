"""One run per book: a lease in Redis that the run renews while it works (ADR 0019).

A lease that expires means that its run is dead: the repair loop then returns the job.
"""

import asyncio
import logging
import time
import uuid

from redis.asyncio import Redis
from redis.exceptions import RedisError

log = logging.getLogger(__name__)

# Renew my own lease, or take it again if it has expired. 0 means that another run holds it.
_RENEW = """
local holder = redis.call('GET', KEYS[1])
if holder and holder ~= ARGV[1] then return 0 end
redis.call('SET', KEYS[1], ARGV[1], 'PX', ARGV[2])
return 1
"""
_RELEASE = """
if redis.call('GET', KEYS[1]) == ARGV[1] then return redis.call('DEL', KEYS[1]) end
return 0
"""


def lease_key(book_id: uuid.UUID) -> str:
    return f"ingestion:lease:{book_id}"


def holds(holder: bytes | str | None, job_id: uuid.UUID) -> bool:
    """Whether the lease value `holder` belongs to a run of this job."""
    text = holder.decode() if isinstance(holder, bytes) else holder
    return text is not None and text.startswith(f"{job_id}:")


class Lease:
    def __init__(self, redis: Redis, key: str, token: str, seconds: float, renew: float) -> None:
        self._redis = redis
        self._key = key
        self._token = token
        self._ms = int(seconds * 1000)
        self._renew = renew

    async def keep(self) -> None:
        """Renew until cancelled. Returns only when another run has taken the book.

        While Redis is away the run goes on, because its writes check the job row. The retries are
        quicker then, so that the lease is back before the repair loop has looked twice.
        """
        wait = self._renew
        while True:
            await asyncio.sleep(wait)
            try:
                mine = await self._redis.eval(_RENEW, 1, self._key, self._token, self._ms)
            except (RedisError, OSError) as error:
                log.warning("could not renew the lease, trying again: %r", error)
                wait = self._renew / 5
                continue
            if not mine:
                return
            wait = self._renew

    async def release(self) -> None:
        try:
            await self._redis.eval(_RELEASE, 1, self._key, self._token)
        except (RedisError, OSError) as error:
            log.warning("could not release the lease, it will expire: %r", error)


async def take(redis: Redis, key: str, owner: str, *, seconds: float, renew: float) -> Lease | None:
    """The lease `key`, or None when another run holds it. Raises when Redis is away."""
    token = f"{owner}:{uuid.uuid4().hex}:{time.time():.0f}"
    if not await redis.set(key, token, nx=True, px=int(seconds * 1000)):
        return None
    return Lease(redis, key, token, seconds, renew)


async def take_lease(
    redis: Redis, book_id: uuid.UUID, job_id: uuid.UUID, *, seconds: float, renew: float
) -> Lease | None:
    """The lease on this book, for a run of this job."""
    return await take(redis, lease_key(book_id), str(job_id), seconds=seconds, renew=renew)
