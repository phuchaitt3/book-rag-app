from collections.abc import Iterator

import pytest
from testcontainers.core.container import DockerContainer
from throwaway_db import qdrant_container, qdrant_url


@pytest.fixture(scope="session", autouse=True)
def no_qdrant_by_default() -> Iterator[None]:
    """The setting's own default is the port of a developer's real Qdrant. Nothing listens here."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("QDRANT_URL", "http://127.0.0.1:1")
        yield


@pytest.fixture(scope="module")
def qdrant() -> Iterator[DockerContainer]:
    with qdrant_container() as container:
        yield container


@pytest.fixture(scope="module")
def app_qdrant(qdrant: DockerContainer) -> Iterator[str]:
    """An app or client that a test of this module creates uses this Qdrant."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("QDRANT_URL", qdrant_url(qdrant))
        yield qdrant_url(qdrant)
