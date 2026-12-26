"""What the last check of the vectors in Qdrant found (ADR 0020).

The worker's check writes it to Redis, and the API shows it at `/metrics`.
"""

import json
from dataclasses import asdict, dataclass

from redis.asyncio import Redis

CHECK_KEY = "vectors:check:last"


@dataclass(frozen=True, slots=True)
class CheckRecord:
    finished_at: float  # Unix time
    out_of_step: int  # books the check could not put right


async def save_check(redis: Redis, record: CheckRecord) -> None:
    # It never expires: an old record is what shows that the check has stopped.
    await redis.set(CHECK_KEY, json.dumps(asdict(record)))


async def read_check(redis: Redis) -> CheckRecord | None:
    raw = await redis.get(CHECK_KEY)
    return None if raw is None else CheckRecord(**json.loads(raw))
