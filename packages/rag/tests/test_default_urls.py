"""Default service URLs must use 127.0.0.1, not `localhost` (#235).

On Windows `localhost` resolves to ::1 first; Ollama listens on IPv4 only, so each new
connection waited about 2 s for the IPv6 attempt to fail (#185). The Compose stack publishes
Postgres and the file store on 127.0.0.1 only, so their defaults follow the same rule (#448).
"""

import inspect
from pathlib import Path

from book_rag.providers import OllamaEmbedder, OllamaLLM
from book_rag.providers.tei import TeiReranker
from book_rag.reading import OllamaPageReader

ROOT = Path(__file__).resolve().parents[3]


def _default_base_url(cls: type) -> str:
    return str(inspect.signature(cls.__init__).parameters["base_url"].default)


def test_provider_default_base_urls_use_loopback_ip() -> None:
    for cls in (OllamaEmbedder, OllamaLLM, OllamaPageReader, TeiReranker):
        url = _default_base_url(cls)
        assert "localhost" not in url, f"{cls.__name__} default {url}"
        assert "127.0.0.1" in url


def test_settings_defaults_use_loopback_ip() -> None:
    names = ("ollama_url", "reranker_url", "database_url", "s3_endpoint_url")
    for rel in ("apps/api/src/book_rag_api/config.py", "apps/worker/src/book_rag_worker/config.py"):
        for line in (ROOT / rel).read_text(encoding="utf-8").splitlines():
            if line.lstrip().startswith(names):
                assert "localhost" not in line, f"{rel}: {line.strip()}"


def test_env_example_uses_loopback_ip_for_services() -> None:
    names = ("OLLAMA_URL", "RERANKER_URL", "DATABASE_URL", "S3_ENDPOINT_URL")
    for line in (ROOT / ".env.example").read_text(encoding="utf-8").splitlines():
        if any(name in line for name in names):
            assert "localhost" not in line, line
