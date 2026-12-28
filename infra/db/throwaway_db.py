"""A throw-away Postgres built from this folder's Dockerfile, for tests and scripts.

The app needs `pg_textsearch` (ADR 0012), which no small published image holds together with
pgvector, so the tests build the image that Compose runs instead of pulling one.
"""

import json
import re
import socket
import subprocess
import time
from collections.abc import Sequence
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
from uuid import UUID

from redis import Redis
from redis.exceptions import RedisError
from testcontainers.community.postgres import PostgresContainer
from testcontainers.community.redis import RedisContainer
from testcontainers.core.container import DockerContainer
from testcontainers.core.wait_strategies import HttpWaitStrategy

from book_rag_api.vector_index import VectorIndex


@lru_cache(maxsize=1)
def image() -> str:
    """Build the database image (cached by Docker after the first time) and return its name.

    The name holds a hash of the Dockerfile, so test runs of two worktrees never swap images. An
    image ID would not do: each build gives a new one, and Docker drops an ID that lost its name.
    """
    folder = Path(__file__).parent
    name = f"book-rag-db:test-{sha256((folder / 'Dockerfile').read_bytes()).hexdigest()[:12]}"
    built = subprocess.run(
        ["docker", "build", "--quiet", "--tag", name, str(folder)],
        capture_output=True,
        text=True,
        check=False,
    )
    if built.returncode != 0:
        raise RuntimeError(f"the database image did not build:\n{built.stderr}")
    return name


def postgres() -> PostgresContainer:
    """A container to use as a context manager; its URL is for asyncpg."""
    return PostgresContainer(image(), driver="asyncpg")


def _compose() -> str:
    return (Path(__file__).parents[2] / "compose.yaml").read_text(encoding="utf-8")


def free_port() -> int:
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port: int = free.getsockname()[1]
        return port


def qdrant_container() -> DockerContainer:
    """A throw-away Qdrant with the image that Compose runs, to use as a context manager. Its port
    on this machine is fixed, so it stays the same when the container restarts."""
    found = re.search(r"image: (qdrant/qdrant:\S+)", _compose())
    assert found is not None
    return (
        DockerContainer(found[1])
        .with_env("QDRANT__TELEMETRY_DISABLED", "true")
        .with_bind_ports(6334, free_port())
        .with_exposed_ports(6333)
        .waiting_for(HttpWaitStrategy(6333, "/readyz"))
    )


def qdrant_url(container: DockerContainer) -> str:
    return f"http://{container.get_container_host_ip()}:{container.get_exposed_port(6334)}"


def redis_container() -> RedisContainer:
    """A throw-away Redis with the image and the command that Compose runs, to use as a context
    manager. Its port on this machine is fixed, so it stays the same when the container restarts."""
    found = re.search(r"image: (redis:\S+)\n\s+command: (\[.*\])", _compose())
    assert found is not None
    # A list, because the command holds an empty argument, which a string would lose.
    container = RedisContainer(found[1]).with_bind_ports(6379, free_port())
    container._command = json.loads(found[2])
    return container


def redis_url(container: RedisContainer) -> str:
    return f"redis://{container.get_container_host_ip()}:{container.get_exposed_port(6379)}/0"


def start_again(container: RedisContainer) -> None:
    """Start a stopped Redis and wait until it has loaded its file and answers."""
    container.get_wrapped_container().start()
    deadline = time.monotonic() + 30
    with Redis.from_url(redis_url(container), socket_timeout=1) as redis:
        while True:
            try:
                redis.ping()
                return
            except RedisError:
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.1)


class WordIndex(VectorIndex):
    """The index the app uses by default: the collection with words. A test that writes a point by
    hand, and is not about words, gives it none."""

    def __init__(self, url: str) -> None:
        super().__init__(url, keywords=True)

    async def upsert(
        self,
        book_id: UUID,
        ids: Sequence[UUID],
        vectors: Sequence[Sequence[float]],
        words: Sequence[str] | None = None,
    ) -> None:
        await super().upsert(book_id, ids, vectors, [""] * len(ids) if words is None else words)
