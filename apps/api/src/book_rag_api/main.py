import asyncio
import logging
import os
from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Annotated

from celery import Celery
from fastapi import Depends, FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from book_rag.providers import (
    LLM,
    CloudflareEmbedder,
    Embedder,
    FakeEmbedder,
    FakeLLM,
    FakeReranker,
    FallbackEmbedder,
    OllamaEmbedder,
    OllamaLLM,
    OpenAICompatLLM,
    Reranker,
    TeiReranker,
)
from book_rag.retrieval import HybridRetriever, RetrievalObserver
from book_rag.tracing import NoopTracer, Tracer
from book_rag_api.answer_slots import build_answer_slots
from book_rag_api.auth import build_verifier
from book_rag_api.books import router as books_router
from book_rag_api.config import Settings, get_settings
from book_rag_api.db import create_engine, create_health_engine, ping
from book_rag_api.draining import StreamTracker
from book_rag_api.jobs import create_queue
from book_rag_api.jobs import router as jobs_router
from book_rag_api.metrics import Metrics, MetricsMiddleware, read_job_rows
from book_rag_api.models import EMBEDDING_DIM
from book_rag_api.observability import (
    RequestIdMiddleware,
    configure_logging,
    install_problem_handlers,
)
from book_rag_api.openapi import add_stream_events
from book_rag_api.rate_limit import build_limiter, short_timeout_redis
from book_rag_api.retrieval import QdrantChunkSearcher, SqlChunkSearcher
from book_rag_api.routers.chat import multi_router as multi_chat_router
from book_rag_api.routers.chat import router as chat_router
from book_rag_api.stand_in import read_failures, stand_in_report
from book_rag_api.storage import ObjectStorage, S3Storage
from book_rag_api.tracing import (
    OtelTracer,
    build_tracing,
    instrument_app,
    instrument_engine,
)
from book_rag_api.vector_checks import read_check
from book_rag_api.vector_index import VectorIndex

if TYPE_CHECKING:
    from opentelemetry.sdk.trace.export import SpanExporter


class HealthStatus(BaseModel):
    status: str


# What Python gives a default thread pool.
USUAL_THREADS = min(32, (os.cpu_count() or 1) + 4)


class ReadyStatus(BaseModel):
    status: str
    database: str


def create_app(
    settings: Settings | None = None,
    *,
    storage: ObjectStorage | None = None,
    queue: Celery | None = None,
    llm: LLM | None = None,
    embedder: Embedder | None = None,
    reranker: Reranker | None = None,
    span_exporter: "SpanExporter | None" = None,
) -> FastAPI:
    """Tests pass a fake `storage`, `llm`, `embedder` and `reranker`, and may pass a
    `span_exporter` to turn tracing on without a collector (#225)."""
    settings = settings or get_settings()
    metrics = Metrics()
    provider = build_tracing(settings.otel_exporter_otlp_endpoint, exporter=span_exporter)
    tracer: Tracer = OtelTracer.from_provider(provider) if provider is not None else NoopTracer()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.settings = settings
        app.state.metrics = metrics
        app.state.tracer = tracer
        app.state.tracer_provider = provider
        app.state.engine = create_engine(settings.database_url)
        app.state.health_engine = create_health_engine(settings.database_url)
        if provider is not None:
            instrument_engine(app.state.engine, provider)
        app.state.storage = storage or _s3_storage(settings)
        app.state.queue = queue or (
            create_queue(settings.redis_url) if settings.redis_url else None
        )
        app.state.llm = llm or _llm(settings)
        app.state.chat_limiter = build_limiter(
            settings.redis_url, "chat", settings.chat_rate_limit, window=60.0
        )
        app.state.answer_slots = build_answer_slots(
            settings.redis_url,
            settings.answer_limit,
            settings.answer_wait,
            settings.answer_max_waiting,
            metrics,
        )
        metrics.answers_in_progress.set_function(lambda: app.state.answer_slots.in_progress)
        if settings.answer_limit > 0:
            # Each running answer holds a thread while it waits for the model's next word, and one
            # copy may run them all. The usual number is added for everything else that uses a
            # thread, above all embedding the next question.
            asyncio.get_running_loop().set_default_executor(
                ThreadPoolExecutor(settings.answer_limit + USUAL_THREADS, "worker")
            )
        app.state.vector_index = build_vector_index(settings)
        if app.state.vector_index is not None and settings.redis_url:
            app.state.vector_check_redis = short_timeout_redis(settings.redis_url)
        if settings.embedding_provider == "cloudflare" and settings.redis_url:
            app.state.stand_in_redis = short_timeout_redis(settings.redis_url)
        app.state.retriever = build_retriever(
            settings,
            async_sessionmaker(app.state.engine),
            app.state.vector_index,
            embedder=embedder,
            reranker=reranker,
            observer=metrics,
            tracer=tracer,
        )
        try:
            yield
        finally:
            # The server has stopped taking connections. Let answers still streaming finish
            # (up to the drain timeout) before the pools they use are closed.
            left = await app.state.streams.drain(settings.shutdown_drain_timeout)
            if left:
                logging.getLogger(__name__).warning(
                    "shutdown: %d answer(s) still streaming after %ss; cutting them off",
                    left,
                    settings.shutdown_drain_timeout,
                )
            if app.state.queue is not None:
                app.state.queue.close()
            await app.state.chat_limiter.aclose()
            await app.state.answer_slots.aclose()
            if app.state.vector_index is not None:
                await app.state.vector_index.aclose()
            if app.state.vector_check_redis is not None:
                await app.state.vector_check_redis.aclose()
            if app.state.stand_in_redis is not None:
                await app.state.stand_in_redis.aclose()
            await app.state.engine.dispose()
            await app.state.health_engine.dispose()
            if provider is not None:
                provider.shutdown()  # flushes spans still queued for the collector

    app = FastAPI(title="book-rag-app API", version="0.1.0", lifespan=lifespan)
    app.state.streams = StreamTracker()
    app.state.settings = settings  # also set before startup: the identity dependency reads it
    app.state.token_verifier = build_verifier(settings)
    # Both opened at startup if Qdrant is the vector store.
    app.state.vector_index = None
    app.state.vector_check_redis = None
    app.state.stand_in_redis = None  # opened at startup if a hosted embedder is used
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.add_middleware(MetricsMiddleware, metrics=metrics)
    app.add_middleware(RequestIdMiddleware)  # outermost: the ID is bound for all the others
    install_problem_handlers(app)

    app.include_router(jobs_router)
    app.include_router(books_router)
    app.include_router(chat_router)
    app.include_router(multi_chat_router)
    add_stream_events(app)
    if provider is not None:
        instrument_app(app, provider)  # last: its middleware wraps all the others

    @app.get("/healthz", tags=["health"])
    async def healthz() -> HealthStatus:
        """Liveness: the process is up. Never touches the database."""
        return HealthStatus(status="ok")

    @app.get("/metrics", include_in_schema=False)
    async def metrics_endpoint(request: Request) -> Response:
        """Prometheus text format (ADR 0010). Unauthenticated: only the scraper may reach it."""
        state = request.app.state
        await metrics.refresh_jobs(lambda: read_job_rows(state.engine))
        if state.vector_check_redis is not None:
            await metrics.refresh_vector_check(lambda: read_check(state.vector_check_redis))
        if state.stand_in_redis is not None:
            await metrics.refresh_stand_in(lambda: read_failures(state.stand_in_redis))
        return Response(metrics.render(), media_type=metrics.content_type)

    @app.get(
        "/readyz",
        tags=["health"],
        response_model=ReadyStatus,
        responses={status.HTTP_503_SERVICE_UNAVAILABLE: {"model": ReadyStatus}},
    )
    async def readyz(
        engine: Annotated[AsyncEngine, Depends(get_health_engine)],
    ) -> JSONResponse:
        """Readiness: the database answers."""
        # Being busy does not count as not ready: a balancer that takes a busy copy out of
        # service sends its load to the others, which then fail the same way (#477).
        # While draining at shutdown (#228) it answers 503, so a balancer stops sending work.
        if app.state.streams.draining:
            return JSONResponse(
                {"status": "draining", "database": "up"},
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        try:
            await ping(engine)
        except (OSError, TimeoutError, SQLAlchemyError):
            return JSONResponse(
                {"status": "unavailable", "database": "down"},
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        return JSONResponse({"status": "ok", "database": "up"})

    return app


def build_vector_index(settings: Settings) -> VectorIndex | None:
    """The connection to Qdrant, for the caller to close, or None if Postgres holds the search.

    It connects on first use, so the app starts without Qdrant. Call it inside the event loop.
    """
    if settings.vector_store != "qdrant":
        return None
    return VectorIndex(settings.qdrant_url, keywords=settings.keyword_store == "qdrant")


def build_retriever(
    settings: Settings,
    sessions: async_sessionmaker[AsyncSession],
    index: VectorIndex | None,
    *,
    embedder: Embedder | None = None,
    reranker: Reranker | None = None,
    observer: RetrievalObserver | None = None,
    tracer: Tracer | None = None,
) -> HybridRetriever:
    """The retriever the chat endpoint uses. The MCP server (`book_rag_api.mcp_server`) builds
    the same one."""
    return HybridRetriever(
        SqlChunkSearcher(sessions) if index is None else QdrantChunkSearcher(sessions, index),
        embedder or _embedder(settings),
        reranker or _reranker(settings),
        rerank_depth=settings.rerank_depth,
        observer=observer,
        tracer=tracer,
    )


def _llm(settings: Settings) -> LLM:
    if settings.llm_provider == "fake":
        return FakeLLM()
    if settings.llm_provider == "ollama":
        return OllamaLLM(settings.llm_model, settings.ollama_url)
    if settings.llm_provider == "openai":
        return OpenAICompatLLM(
            settings.llm_model,
            settings.llm_base_url,
            settings.llm_api_key,
            settings.llm_reasoning_effort,
            settings.llm_max_tokens,
        )
    raise ValueError(f"unknown llm provider {settings.llm_provider!r}")


def _embedder(settings: Settings) -> Embedder:
    if settings.embedding_provider == "fake":
        return FakeEmbedder(EMBEDDING_DIM)
    if settings.embedding_provider == "ollama":
        return OllamaEmbedder(settings.embedding_model, EMBEDDING_DIM, settings.ollama_url)
    if settings.embedding_provider == "cloudflare":
        return FallbackEmbedder(
            CloudflareEmbedder(
                settings.cloudflare_account_id, settings.cloudflare_api_token, EMBEDDING_DIM
            ),
            OllamaEmbedder(settings.embedding_model, EMBEDDING_DIM, settings.ollama_url),
            stand_in_report(settings.redis_url),
        )
    raise ValueError(f"unknown embedding provider {settings.embedding_provider!r}")


def _reranker(settings: Settings) -> Reranker | None:
    if settings.reranker_provider == "none":
        return None
    if settings.reranker_provider == "fake":
        return FakeReranker()
    return TeiReranker(settings.reranker_url, settings.rerank_timeout)


def _s3_storage(settings: Settings) -> S3Storage:
    s3 = S3Storage(
        endpoint_url=settings.s3_endpoint_url,
        bucket=settings.s3_bucket,
        access_key=settings.s3_access_key,
        secret_key=settings.s3_secret_key,
        region=settings.s3_region,
    )
    try:
        s3.ensure_bucket()
    except Exception:  # storage may come up later; uploads fail until it does
        logging.getLogger(__name__).warning("object storage is not reachable at startup")
    return s3


def get_health_engine(request: Request) -> AsyncEngine:
    engine: AsyncEngine = request.app.state.health_engine
    return engine


configure_logging()
app = create_app()
