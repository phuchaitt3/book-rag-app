"""Ask a question about one book; the answer streams back as server-sent events.

Events, in order: `citations` (once, before the first token), `token` (many), then `done`.
If the model fails part-way, `error` is sent instead of `done`. When the book has no passage
good enough to answer from, the reply is a fixed "not found" text with no citations, the model
is not called, and `done` carries `abstained: true` (#222).
"""

import asyncio
import json
import logging
import math
import time
import uuid
from collections.abc import AsyncIterator, Mapping, Sequence
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from book_rag.providers import LLM, LLMLimitReached, LLMRefused, LLMUnavailable, Message
from book_rag.retrieval import HybridRetriever, RetrievedChunk
from book_rag.tracing import NoopTracer, Tracer
from book_rag_api.answer_slots import RETRY_AFTER_S, AnswerSlots, PlaceResponse
from book_rag_api.auth import Owner
from book_rag_api.config import Settings
from book_rag_api.draining import StreamTracker
from book_rag_api.metrics import Metrics
from book_rag_api.models import Book, IngestionJob
from book_rag_api.prompts import NO_PASSAGES_REPLY, NOT_FOUND_REPLY, build_messages
from book_rag_api.rate_limit import Limiter

router = APIRouter(prefix="/books", tags=["chat"])
# A question over a chosen set of books (#89, brief multi-book-chat.md, option A).
multi_router = APIRouter(tags=["chat"])
MAX_CHAT_BOOKS = 10
log = logging.getLogger(__name__)


class HistoryTurn(BaseModel):
    """One earlier turn, held by the client. Untrusted: the client can write either role."""

    role: Literal["user", "assistant"]
    text: Annotated[str, Field(min_length=1)]


class ChatRequest(BaseModel):
    question: Annotated[str, Field(min_length=1, max_length=2000)]
    top_k: Annotated[int, Field(ge=1, le=20)] = 6
    # Earlier turns, oldest first (#53). The API keeps no conversation; the caps are settings
    # (`chat_history_max_turns`, `chat_history_max_chars`) checked in `check_history`.
    history: list[HistoryTurn] = Field(default_factory=list)


class MultiChatRequest(ChatRequest):
    """A question over a chosen set of 1 to 10 books; repeated ids count once."""

    book_ids: Annotated[list[uuid.UUID], Field(min_length=1, max_length=MAX_CHAT_BOOKS)]


def check_history(history: list[HistoryTurn], settings: Settings) -> None:
    """Refuse (422) history over the configured caps, so the prompt stays bounded."""
    if len(history) > settings.chat_history_max_turns:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"history has {len(history)} turns; at most {settings.chat_history_max_turns}",
        )
    for turn in history:
        if len(turn.text) > settings.chat_history_max_chars:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                f"a history turn is over {settings.chat_history_max_chars} characters",
            )


def search_query(question: str, history: list[HistoryTurn]) -> str:
    """The string to search with: the last earlier user question joined to the new one (option
    Q2 of the brief; no model call). Assistant text is left out so a long answer cannot swamp
    the question. With no history it is the question itself."""
    previous = next((t.text for t in reversed(history) if t.role == "user"), None)
    return question if previous is None else f"{previous}\n{question}"


class Citation(BaseModel):
    number: int
    chunk_id: uuid.UUID
    book_id: uuid.UUID
    book_title: str
    section: str | None
    page: int | None
    # The passage's relevance score: the reranker's, or the fused score if no reranker ran.
    score: float


class TokenEvent(BaseModel):
    """One piece of the answer text."""

    text: str


class DoneEvent(BaseModel):
    """The answer is complete."""

    # True when the reply is the fixed not-found text, not an answer from the book.
    abstained: bool = False


class ErrorEvent(BaseModel):
    """The model failed part-way; the answer is cut short."""

    message: str


# The payload of each event. OpenAPI cannot describe a stream, so `book_rag_api.openapi`
# adds these to the document's schemas for the web app's generated types.
STREAM_EVENT_MODELS: tuple[type[BaseModel], ...] = (Citation, TokenEvent, DoneEvent, ErrorEvent)


def sse(event: str, data: Any) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def citations_for(
    book: Book, chunks: list[RetrievedChunk], titles: Mapping[uuid.UUID, str] | None = None
) -> list[Citation]:
    """With `titles` (book id to title; a question over several books) each citation names the
    book its own passage came from, otherwise every passage is from `book`."""

    def owner_of(c: RetrievedChunk) -> tuple[uuid.UUID, str]:
        if titles is not None and c.book_id is not None and c.book_id in titles:
            return c.book_id, titles[c.book_id]
        return book.id, book.title

    return [
        Citation(
            number=n,
            chunk_id=c.id,
            book_id=owner_of(c)[0],
            book_title=owner_of(c)[1],
            section=c.section_path,
            page=c.page,
            score=c.score,
        )
        for n, c in enumerate(chunks, start=1)
    ]


def abstain_reason(chunks: list[RetrievedChunk], settings: Settings) -> str | None:
    """Why the question should get the not-found reply, or None to answer it.

    The best passage is the first (both the fused and the reranked order put it there). Its
    score is compared with the threshold for its own scale; a threshold of None never abstains.
    """
    if not chunks:
        return "no_passages"
    best = chunks[0]
    threshold = settings.abstain_below_reranked if best.reranked else settings.abstain_below_fused
    if threshold is not None and best.score < threshold:
        return "low_score"
    return None


def answer_error_reason(error: Exception) -> str:
    """One of `metrics.ANSWER_ERRORS`. The Ollama adapter raises plain connection errors."""
    if isinstance(error, LLMLimitReached):  # also an LLMRefused
        return "limit"
    if isinstance(error, LLMRefused):
        return "refused"
    if isinstance(error, (LLMUnavailable, OSError)):  # a TimeoutError is an OSError
        return "no_reply"
    return "other"


async def with_timeouts(
    pieces: AsyncIterator[str], *, idle: float, total: float
) -> AsyncIterator[str]:
    """Pass `pieces` through; raise TimeoutError if one takes over `idle` seconds or the whole
    stream takes over `total`."""
    iterator = pieces.__aiter__()
    try:
        async with asyncio.timeout(total):
            while True:
                try:
                    piece = await asyncio.wait_for(anext(iterator), idle)
                except StopAsyncIteration:
                    return
                yield piece
    finally:
        aclose = getattr(iterator, "aclose", None)
        if aclose is not None:
            await aclose()


async def answer_events(
    llm: LLM,
    book: Book,
    question: str,
    chunks: list[RetrievedChunk],
    *,
    history: list[Message] | None = None,
    idle_timeout: float = 30.0,
    total_timeout: float = 180.0,
    abstain: str | None = None,
    metrics: Metrics | None = None,
    started: float | None = None,
    tracer: Tracer | None = None,
    titles: Mapping[uuid.UUID, str] | None = None,
) -> AsyncIterator[str]:
    """`titles` (book id to title) marks a question over several books: citations and the prompt
    then name each passage's own book, and `book` only stands in for a passage with no book id.
    `started` is `time.perf_counter()` at the request's start; with `metrics` it times the
    first token of a model answer. `tracer` opens the `llm.stream` span (its child `llm.first_token`
    ends at the first piece)."""
    tracer = tracer or NoopTracer()
    if abstain is not None:
        if metrics is not None:
            metrics.abstained(abstain)
        # No citations: the passages found are not what the reply rests on.
        reply = NO_PASSAGES_REPLY if abstain == "no_passages" else NOT_FOUND_REPLY
        yield sse("citations", [])
        yield sse("token", TokenEvent(text=reply).model_dump())
        yield sse("done", DoneEvent(abstained=True).model_dump())
        return
    citations = citations_for(book, chunks, titles)
    yield sse("citations", [c.model_dump(mode="json") for c in citations])
    try:
        with tracer.span("llm.stream", book_id=str(book.id), citations=len(citations)) as span:
            stream = llm.stream(
                build_messages(question, book.title, chunks, history or (), book_titles=titles)
            )
            pieces = with_timeouts(stream, idle=idle_timeout, total=total_timeout)
            with tracer.span("llm.first_token", book_id=str(book.id)):
                first = await anext(pieces, None)
            count = 0
            if first is not None:
                if metrics is not None and started is not None:
                    metrics.first_token(time.perf_counter() - started)
                count = 1
                yield sse("token", TokenEvent(text=first).model_dump())
                async for piece in pieces:
                    count += 1
                    yield sse("token", TokenEvent(text=piece).model_dump())
            span.set_attribute("pieces", count)
    except asyncio.CancelledError:
        # The server cancels the response when the client disconnects. Leaving the `async for`
        # closed the model stream (with_timeouts' finally), which stops the call and the
        # tokens it bills for.
        log.info("client disconnected; model call cancelled")
        if metrics is not None:
            metrics.client_disconnected()
        raise
    except TimeoutError as error:
        log.warning("model stream timed out")
        if metrics is not None:
            metrics.answer_failed(answer_error_reason(error))
        yield sse("error", ErrorEvent(message="the model took too long; try again").model_dump())
        return
    except Exception as error:
        log.exception("model failed while streaming an answer")
        if metrics is not None:
            metrics.answer_failed(answer_error_reason(error))
        yield sse("error", ErrorEvent(message="the model failed; try again").model_dump())
        return
    if metrics is not None:
        metrics.answer_finished()
    yield sse("done", DoneEvent().model_dump())


async def latest_job_statuses(
    session: AsyncSession, book_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, str]:
    """The status of each book's latest ingestion job; a book with no job is left out."""
    rows = await session.execute(
        select(IngestionJob.book_id, IngestionJob.status)
        .where(IngestionJob.book_id.in_(book_ids))
        .ext(distinct_on(IngestionJob.book_id))
        .order_by(IngestionJob.book_id, IngestionJob.created_at.desc())
    )
    return {book_id: job_status for book_id, job_status in rows}


async def stream_answer(
    request: Request,
    owner: str,
    book_ids: list[uuid.UUID],
    body: ChatRequest,
    *,
    multi: bool,
) -> StreamingResponse:
    """The shared chat path: limits, then `prepare_answer`, then the event stream.
    `multi` is the several-books route; the one-book route keeps its own wording and prompt."""
    started = time.perf_counter()
    settings: Settings = request.app.state.settings
    limiter: Limiter = request.app.state.chat_limiter
    check_history(body.history, settings)
    # Per user, not per address: behind a load balancer every request has the balancer's address.
    wait = await limiter.check(owner)
    if wait is not None:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "too many questions; slow down",
            headers={"Retry-After": str(math.ceil(wait))},
        )
    # Before any other work, so a refused question costs almost nothing (ADR 0015).
    slots: AnswerSlots = request.app.state.answer_slots
    place = await slots.take()
    if place is None:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "too many people are asking right now; try again in a few seconds",
            headers={"Retry-After": str(RETRY_AFTER_S)},
        )
    try:
        events = await prepare_answer(request, owner, book_ids, body, multi=multi, started=started)
    except BaseException:
        slots.give_back(place)
        raise
    return PlaceResponse(
        events,
        slots,
        place,
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


async def prepare_answer(
    request: Request,
    owner: str,
    book_ids: list[uuid.UUID],
    body: ChatRequest,
    *,
    multi: bool,
    started: float,
) -> AsyncIterator[str]:
    """Books, readiness and retrieval; returns the event stream, not yet started."""
    engine: AsyncEngine = request.app.state.engine
    retriever: HybridRetriever = request.app.state.retriever
    llm: LLM = request.app.state.llm
    settings: Settings = request.app.state.settings
    async with AsyncSession(engine, expire_on_commit=False) as session:
        found = {
            b.id: b
            for b in await session.scalars(
                select(Book).where(Book.id.in_(book_ids), Book.owner_id == owner)
            )
        }
        jobs = await latest_job_statuses(session, book_ids)
    missing = [i for i in book_ids if i not in found]
    if missing:
        # Someone else's book answers the same as an unknown one (no probing of ids).
        detail = "books not found: " + ", ".join(str(i) for i in missing)
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail if multi else "book not found")
    # Chunks are committed before their embeddings, and a re-run replaces them, so until the
    # latest job succeeds the search would quietly use part of the book (ADR 0004).
    not_ready = [(i, jobs[i]) for i in book_ids if i in jobs and jobs[i] != "succeeded"]
    if not_ready:
        if multi:
            detail = "books not ready yet: " + ", ".join(
                f"{found[i].title} ({i}) is {job_status}" for i, job_status in not_ready
            )
        else:
            detail = f"the book is not ready yet: its ingestion is {not_ready[0][1]}"
        raise HTTPException(status.HTTP_409_CONFLICT, detail)
    try:
        async with asyncio.timeout(settings.retrieval_timeout):
            chunks = await retriever.retrieve(
                book_ids,
                search_query(body.question, body.history),
                owner_id=owner,
                top_k=body.top_k,
            )
    except Exception:
        # The embedder (Ollama) or the search failed before any byte was sent, so a status
        # code can still say so; once the stream starts only an `error` event can.
        log.exception("retrieval failed")
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "search is unavailable; try again"
        ) from None
    events = answer_events(
        llm,
        found[book_ids[0]],
        body.question,
        chunks,
        history=[Message(t.role, t.text) for t in body.history],
        idle_timeout=settings.llm_idle_timeout,
        total_timeout=settings.llm_total_timeout,
        abstain=abstain_reason(chunks, settings),
        metrics=request.app.state.metrics,
        started=started,
        tracer=request.app.state.tracer,
        titles={i: found[i].title for i in book_ids} if multi else None,
    )
    tracker: StreamTracker = request.app.state.streams
    return tracker.wrap(events)


@router.post("/{book_id}/chat")
async def chat(
    book_id: uuid.UUID, body: ChatRequest, request: Request, owner: Owner
) -> StreamingResponse:
    return await stream_answer(request, owner, [book_id], body, multi=False)


@multi_router.post("/chat")
async def chat_books(body: MultiChatRequest, request: Request, owner: Owner) -> StreamingResponse:
    """Ask one question over 1 to 10 books; each citation names its own book."""
    book_ids = list(dict.fromkeys(body.book_ids))
    return await stream_answer(request, owner, book_ids, body, multi=True)
