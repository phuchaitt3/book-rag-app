"""A throw-away Postgres built from this folder's Dockerfile, for tests and scripts.

The app needs `pg_textsearch` (ADR 0012), which no small published image holds together with
pgvector, so the tests build the image that Compose runs instead of pulling one.
"""

import re
import subprocess
from functools import lru_cache
from hashlib import sha256
from pathlib import Path

from testcontainers.community.postgres import PostgresContainer
from testcontainers.community.redis import RedisContainer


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


def redis_container() -> RedisContainer:
    """A throw-away Redis of the image that Compose runs, to use as a context manager."""
    compose = (Path(__file__).parents[2] / "compose.yaml").read_text(encoding="utf-8")
    return RedisContainer(re.findall(r"image: (redis:\S+)", compose)[0])
