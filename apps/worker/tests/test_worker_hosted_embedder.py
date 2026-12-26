"""Both processes build the same embedder from the same two settings (ADR 0021)."""

import pytest

from book_rag.providers import FallbackEmbedder
from book_rag_worker.config import WorkerSettings
from book_rag_worker.worker import create_embedder


def test_cloudflare_comes_with_the_local_model_as_stand_in(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("EMBEDDING_PROVIDER", "cloudflare")
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "acc")
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "key")
    assert isinstance(create_embedder(WorkerSettings(_env_file=None)), FallbackEmbedder)
    monkeypatch.delenv("CLOUDFLARE_API_TOKEN")
    with pytest.raises(ValueError, match="CLOUDFLARE_API_TOKEN"):
        create_embedder(WorkerSettings(_env_file=None))
