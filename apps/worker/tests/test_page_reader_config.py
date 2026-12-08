from book_rag.reading import OllamaPageReader, TesseractReader
from book_rag_worker.config import WorkerSettings
from book_rag_worker.worker import create_page_reader


def _settings(**values: object) -> WorkerSettings:
    return WorkerSettings(_env_file=None, **values)  # type: ignore[arg-type,call-arg]


def test_no_page_reader_by_default() -> None:
    assert create_page_reader(_settings()) is None


def test_tesseract_stays_available() -> None:
    assert isinstance(create_page_reader(_settings(page_reader="tesseract")), TesseractReader)


def test_ollama_reader_uses_the_model_timeout_and_url_settings() -> None:
    default = create_page_reader(_settings(page_reader="ollama"))
    assert isinstance(default, OllamaPageReader)
    assert (default.model, default.timeout) == ("qwen3.5:0.8b", 180.0)
    chosen = create_page_reader(
        _settings(page_reader="ollama", page_reader_model="other", page_reader_timeout=9)
    )
    assert isinstance(chosen, OllamaPageReader)
    assert (chosen.model, chosen.timeout) == ("other", 9.0)
