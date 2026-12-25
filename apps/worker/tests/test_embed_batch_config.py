import pytest

from book_rag_worker.config import WorkerSettings


def _settings() -> WorkerSettings:
    return WorkerSettings(_env_file=None)  # type: ignore[call-arg]


def test_an_upload_sends_one_chunk_per_embedding_request_by_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A question waits for the whole request in front of it (ADR 0017).
    monkeypatch.delenv("EMBED_BATCH_SIZE", raising=False)
    assert _settings().embed_batch_size == 1


def test_the_request_size_can_be_raised_for_another_embedding_server(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("EMBED_BATCH_SIZE", "16")
    assert _settings().embed_batch_size == 16
