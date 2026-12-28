from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from book_rag.reading.ollama import DEFAULT_MODEL


class WorkerSettings(BaseSettings):
    """Worker settings, from environment variables (and `.env`, `.env.local` in development)."""

    model_config = SettingsConfigDict(
        env_file=(".env", ".env.local"), env_file_encoding="utf-8", extra="ignore"
    )

    database_url: str = "postgresql+asyncpg://bookrag:bookrag@127.0.0.1:5432/bookrag"
    # The upload queue and the leases of the running books (ADR 0019).
    redis_url: str = "redis://127.0.0.1:6379/0"
    # Where vectors are searched (ADR 0020); the same settings as the API's. With "qdrant" an
    # upload ends with a copy of its vectors there.
    vector_store: Literal["postgres", "qdrant"] = "qdrant"
    # Which Qdrant collection the copy fills. It does not follow `vector_store`: the runbook fills
    # the collection with words while questions still search in Postgres.
    keyword_store: Literal["postgres", "qdrant"] = "qdrant"
    qdrant_url: str = "http://127.0.0.1:6334"  # the gRPC port, not the HTTP port 6333
    # Where uploaded PDFs live (Book.storage_key is a path below it).
    storage_dir: Path = Path("storage")
    # When set, uploads are read from this S3-compatible store instead of `storage_dir`.
    s3_endpoint_url: str | None = None
    s3_bucket: str = "books"
    s3_access_key: str = "local"
    s3_secret_key: str = "local"
    s3_region: str = "auto"
    embedding_provider: str = "ollama"  # "ollama", "cloudflare" or "fake" (no model)
    embedding_model: str = "bge-m3"
    # "cloudflare" only: its hosted bge-m3; the model at `ollama_url` stands in (ADR 0021).
    cloudflare_account_id: str = ""
    cloudflare_api_token: str = ""
    ollama_url: str = "http://127.0.0.1:11434"
    # Chunks per embedding request. A question waits for the whole request in front of it, so small
    # is better with Ollama, which gains nothing from larger ones. Measure again for another
    # embedding server (ADR 0017).
    embed_batch_size: int = Field(default=1, ge=1)
    # Ingestion jobs this worker runs at once, each in a process of its own (one at a time on
    # Windows). docs/operations/worker-concurrency.md has the measurements.
    worker_concurrency: int = Field(default=1, ge=1)
    # On SIGTERM the worker takes no new job and lets the running ones finish for this many
    # seconds; after that the job goes back to the queue (#228). Keep it under the platform's
    # termination grace period (Kubernetes: 30 s by default).
    shutdown_timeout: float = Field(default=20.0, ge=0)
    # Reading image-only pages (brief-image-pages.md): "tesseract" (the default, #356) runs the
    # tesseract binary (a system package) on each flagged page, "none" skips them, "ollama" asks a
    # vision model at `ollama_url` (docs/benchmarks/page-readers.md compares them).
    page_reader: Literal["none", "tesseract", "ollama"] = "tesseract"
    page_reader_model: str = DEFAULT_MODEL  # used by "ollama"
    page_reader_timeout: float = Field(default=300.0, gt=0)  # seconds per page, "ollama"
    # Vietnamese alone: 40% fewer wrong accents than "vie+eng" on the scanned test pages (#342).
    tesseract_languages: str = "vie"
    tesseract_command: str = "tesseract"
    # Tracing (#225): off unless set, for example http://localhost:4318.
    otel_exporter_otlp_endpoint: str | None = None
    # A running job without progress for this long is failed by the repair loop. A waiting job may
    # wait as long as it takes.
    stuck_job_minutes: int = 60


@lru_cache
def get_worker_settings() -> WorkerSettings:
    return WorkerSettings()
