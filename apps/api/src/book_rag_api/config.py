from functools import lru_cache
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Measured defaults, docs/benchmarks/abstain.md ("Current default"). The reranked cut-off is the
# F1-chosen 0.6929 of #428; before it the default was 0.2557 (#222).
ABSTAIN_RERANKED: float | None = 0.6929
ABSTAIN_FUSED: float | None = 0.0299


class Settings(BaseSettings):
    """Runtime settings, read from environment variables (and `.env`, `.env.local` in development).

    `neon env pull` writes `.env.local`, so a pulled Neon `DATABASE_URL` wins over `.env`.
    Real environment variables (Compose, Cloud Run) win over both files.
    """

    model_config = SettingsConfigDict(
        env_file=(".env", ".env.local"), env_file_encoding="utf-8", extra="ignore"
    )

    # Only "development" and "test" accept the X-Dev-User header in place of a sign-in (auth.py), so
    # a host that forgets this setting refuses it.
    environment: str = "production"
    database_url: str = "postgresql+asyncpg://bookrag:bookrag@127.0.0.1:5432/bookrag"
    # Direct (non-pooler) connection for migrations; falls back to `database_url`.
    database_url_unpooled: str | None = None
    # Whose library the MCP server (a local stdio process, no login) reads: its fixed owner id.
    # The default is the dev owner, which owns the books uploaded before owners existed.
    mcp_owner_id: str = "dev-user"
    # Sign-in (ADR 0006). The issuer is the web app's public address (its BETTER_AUTH_URL); unset,
    # no token is accepted. The keys are read from <issuer>/api/auth/jwks unless the API reaches
    # the web app at another address (in Compose: http://web:3000/api/auth/jwks).
    auth_issuer: str | None = None
    auth_jwks_url: str | None = None
    auth_audience: str = "book-rag-api"
    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:3000"])
    # S3-compatible object storage: SeaweedFS locally, Cloudflare R2 in production.
    s3_endpoint_url: str = "http://127.0.0.1:8333"
    s3_bucket: str = "books"
    s3_access_key: str = "local"
    s3_secret_key: str = "local"
    s3_region: str = "auto"
    max_upload_bytes: int = 50 * 1024 * 1024
    max_upload_pages: int = 1000
    # Books one user may have queued or in work at once (#550); 0 turns the limit off. Counted from
    # the job rows in Postgres, so it holds over all API copies and with any queue. 3 is a
    # judgement, not a measurement: a few books in one go, and nobody waits behind more than three
    # books of the same person.
    max_unfinished_books: int = Field(default=3, ge=0)
    # Chat: "ollama", "openai" (an OpenAI-compatible server such as llama.cpp, see llm_base_url) or
    # "fake" (no model, for tests and load tests). The embedding model must
    # match the one the worker used to embed the chunks.
    llm_provider: str = "ollama"
    llm_model: str = "qwen2.5:0.5b-instruct"
    embedding_provider: str = "ollama"  # "ollama", "cloudflare" or "fake"
    embedding_model: str = "bge-m3"
    # "cloudflare" only: its hosted bge-m3; the model at `ollama_url` stands in (ADR 0021).
    cloudflare_account_id: str = ""
    cloudflare_api_token: str = ""
    ollama_url: str = "http://127.0.0.1:11434"
    llm_base_url: str = "http://127.0.0.1:8080"
    llm_api_key: str = ""
    # "openai" only, for a model that thinks before it answers: "low", "medium" or "high".
    llm_reasoning_effort: str = ""
    # "openai" only: the longest answer in tokens, thinking included. 512 stops a small model that
    # repeats itself; a hosted model needs more (docs/operations/hosting.md).
    llm_max_tokens: int = Field(default=512, ge=1)
    # Chat limits (#191). Retrieval (embedding the question plus the search) gets
    # `retrieval_timeout` seconds. The model stream may pause at most `llm_idle_timeout` seconds
    # between pieces and run at most `llm_total_timeout` seconds in all. Each signed-in user may
    # send `chat_rate_limit` questions per minute (0 turns the limit off). With `redis_url` set
    # that holds over all API copies together (#399); unset, each process counts on its own.
    retrieval_timeout: float = Field(default=20.0, gt=0)
    llm_idle_timeout: float = Field(default=30.0, gt=0)
    llm_total_timeout: float = Field(default=180.0, gt=0)
    chat_rate_limit: int = Field(default=30, ge=0)
    redis_url: str | None = None
    # Where vectors are searched (ADR 0020); the worker needs the same value. "postgres" is the way
    # back. Before returning to "qdrant", fill it (docs/operations/runbook.md, "Filling Qdrant from
    # Postgres").
    vector_store: Literal["postgres", "qdrant"] = "qdrant"
    # Where keywords are searched (ADR 0023); the worker needs the same value. "qdrant" needs
    # `vector_store` "qdrant": the words sit in the same points, in their own collection, which the
    # worker's check fills. "postgres" is the way back; unset, it follows `vector_store`.
    keyword_store: Literal["postgres", "qdrant"] = "qdrant"
    # Qdrant's gRPC port, not its HTTP port 6333.
    qdrant_url: str = "http://127.0.0.1:6334"
    # Answers in progress at once, over all API copies when `redis_url` is set (ADR 0015); 0 turns
    # the limit off. The model server works on a fixed number of answers and queues the rest, so
    # the limit is what that server starts answering well inside `llm_idle_timeout`. 4 is measured
    # for Ollama on a 6 GB laptop card, which works on one answer at a time
    # (docs/benchmarks/load-test.md); another server needs its own number. When all places are
    # taken, up to `answer_max_waiting` questions per process wait at most `answer_wait` seconds;
    # the others get 503 at once.
    answer_limit: int = Field(default=4, ge=0)
    answer_wait: float = Field(default=3.0, ge=0)
    answer_max_waiting: int = Field(default=8, ge=0)
    # Chat history (#53, docs/design/brief-chat-history.md): the client sends earlier turns; the
    # API keeps none. A request with more than `chat_history_max_turns` turns, or a turn longer
    # than `chat_history_max_chars` characters, is refused with 422. Values are a first guess,
    # to be tuned by the follow-up measurement in the brief.
    chat_history_max_turns: int = Field(default=6, ge=0)
    chat_history_max_chars: int = Field(default=1500, ge=1)
    # Shutdown (#228): on SIGTERM the API stops taking connections, then waits up to this many
    # seconds for answers still streaming before it closes the pools. Keep it under the
    # platform's termination grace period; run uvicorn with `--timeout-graceful-shutdown`
    # set to the same value so it does not cut the streams first.
    shutdown_drain_timeout: float = Field(default=20.0, ge=0)
    # Reranker (ADR 0009): "none" (default), "fake" (tests), or "tei" (the Compose service).
    # Only the top `rerank_depth` fused candidates are scored; on an error or after
    # `rerank_timeout` seconds the fused order is used.
    reranker_provider: Literal["none", "fake", "tei"] = "none"
    reranker_url: str = "http://127.0.0.1:8080"
    rerank_depth: int = Field(default=20, ge=1, le=60)
    rerank_timeout: float = Field(default=10.0, gt=0)
    # Abstain (#222): when the best passage scores under the threshold the chat endpoint
    # replies with a fixed "not found in this book" answer and does not call the model. The
    # two scores are on different scales (the reranker's relevance score, or the fused RRF
    # score when no reranker ran), so each has its own threshold; None turns that one off.
    # Defaults: see docs/benchmarks/abstain.md.
    abstain_below_reranked: float | None = ABSTAIN_RERANKED
    abstain_below_fused: float | None = ABSTAIN_FUSED
    # Tracing (#225): off unless this is set, for example http://localhost:4318 (Jaeger, see
    # docs/operations/tracing.md). Same name as the standard OpenTelemetry variable.
    otel_exporter_otlp_endpoint: str | None = None

    @model_validator(mode="after")
    def _keywords_need_qdrant(self) -> "Settings":
        # Silently keeping Postgres would let a test measure the wrong search.
        if self.vector_store != "qdrant" and "keyword_store" not in self.model_fields_set:
            self.keyword_store = "postgres"  # unset, it goes back to Postgres with the vectors
        if self.keyword_store == "qdrant" and self.vector_store != "qdrant":
            raise ValueError("keyword_store 'qdrant' needs vector_store 'qdrant'")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
