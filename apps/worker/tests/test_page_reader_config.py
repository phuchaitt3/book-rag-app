import pytest

from book_rag.reading import OllamaPageReader, TesseractReader
from book_rag_worker.config import WorkerSettings
from book_rag_worker.worker import create_page_reader


def _settings(**values: object) -> WorkerSettings:
    return WorkerSettings(_env_file=None, **values)  # type: ignore[arg-type,call-arg]


def test_tesseract_reads_pages_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PAGE_READER", raising=False)
    monkeypatch.delenv("TESSERACT_LANGUAGES", raising=False)
    reader = create_page_reader(_settings())
    assert isinstance(reader, TesseractReader)
    assert reader.languages == "vie"


def test_none_switches_page_reading_off() -> None:
    assert create_page_reader(_settings(page_reader="none")) is None


def test_ollama_reader_uses_the_model_timeout_and_url_settings() -> None:
    default = create_page_reader(_settings(page_reader="ollama"))
    assert isinstance(default, OllamaPageReader)
    assert (default.model, default.timeout) == ("qwen3.5:0.8b", 300.0)
    chosen = create_page_reader(
        _settings(page_reader="ollama", page_reader_model="other", page_reader_timeout=9)
    )
    assert isinstance(chosen, OllamaPageReader)
    assert (chosen.model, chosen.timeout) == ("other", 9.0)
