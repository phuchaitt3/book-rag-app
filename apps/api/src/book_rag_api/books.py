"""Upload a book and list the library."""

import asyncio
import logging
import uuid
from datetime import datetime
from typing import Annotated

import pypdfium2 as pdfium
from celery import Celery
from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile, status
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from book_rag.pdfium_lock import PDFIUM_LOCK
from book_rag_api.auth import Owner
from book_rag_api.config import Settings
from book_rag_api.jobs import count_unfinished_books, hand_to_worker, lock_uploads
from book_rag_api.models import Book, IngestionJob
from book_rag_api.storage import ObjectStorage
from book_rag_api.vector_index import VectorIndex

router = APIRouter(prefix="/books", tags=["books"])

log = logging.getLogger(__name__)

_CHUNK = 1024 * 1024

# Seconds a delete waits for Qdrant. Longer gains nothing: points without a book in Postgres are
# never shown, and the check removes them later (ADR 0020).
_VECTOR_DELETE_TIMEOUT = 2.0


class BookOut(BaseModel):
    id: uuid.UUID
    title: str
    author: str | None
    language: str
    page_count: int | None
    created_at: datetime


class UploadedBook(BaseModel):
    book: BookOut
    job_id: uuid.UUID


def _engine(request: Request) -> AsyncEngine:
    engine: AsyncEngine = request.app.state.engine
    return engine


def _storage(request: Request) -> ObjectStorage:
    storage: ObjectStorage = request.app.state.storage
    return storage


def _queue(request: Request) -> Celery | None:
    queue: Celery | None = request.app.state.queue
    return queue


def _vector_index(request: Request) -> VectorIndex | None:
    index: VectorIndex | None = request.app.state.vector_index
    return index


def _settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def _count_pages(data: bytes) -> int:
    with PDFIUM_LOCK:
        try:
            doc = pdfium.PdfDocument(data)
        except pdfium.PdfiumError as error:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT, "not a readable PDF"
            ) from error
        try:
            return len(doc)
        finally:
            doc.close()


async def _read_capped(file: UploadFile, limit: int) -> bytes:
    """Read the upload, stopping as soon as it passes `limit` bytes."""
    parts: list[bytes] = []
    size = 0
    while chunk := await file.read(_CHUNK):
        size += len(chunk)
        if size > limit:
            raise HTTPException(
                status.HTTP_413_CONTENT_TOO_LARGE, f"file is larger than {limit} bytes"
            )
        parts.append(chunk)
    return b"".join(parts)


async def _refuse_over_limit(session: AsyncSession, owner: str, limit: int) -> None:
    """429 when `owner` already has `limit` unfinished books. No Retry-After header: how long
    a book takes depends on its pages and on the queue."""
    if limit and await count_unfinished_books(session, owner) >= limit:
        books = "1 book" if limit == 1 else f"{limit} books"
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            f"you can have {books} waiting or in progress at a time; "
            "upload this one again when one of them has finished",
        )


@router.post("", status_code=status.HTTP_201_CREATED)
async def upload_book(
    owner: Owner,
    file: Annotated[UploadFile, File()],
    engine: Annotated[AsyncEngine, Depends(_engine)],
    storage: Annotated[ObjectStorage, Depends(_storage)],
    queue: Annotated[Celery | None, Depends(_queue)],
    settings: Annotated[Settings, Depends(_settings)],
    title: Annotated[str | None, Form()] = None,
    author: Annotated[str | None, Form()] = None,
    language: Annotated[str, Form(max_length=8)] = "vi",
) -> UploadedBook:
    """Store the PDF, create the book and queue its ingestion."""
    limit = settings.max_unfinished_books
    # A first look, without the lock: a refused upload is not opened, counted or stored.
    async with AsyncSession(engine) as session:
        await _refuse_over_limit(session, owner, limit)
    data = await _read_capped(file, settings.max_upload_bytes)
    if not data.startswith(b"%PDF-"):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "file is not a PDF")
    pages = await asyncio.to_thread(_count_pages, data)
    if pages > settings.max_upload_pages:
        raise HTTPException(
            status.HTTP_413_CONTENT_TOO_LARGE,
            f"PDF has {pages} pages; the limit is {settings.max_upload_pages}",
        )

    book_id = uuid.uuid4()
    key = f"books/{book_id}/original.pdf"
    await storage.put(key, data)
    fallback = (file.filename or "Untitled").removesuffix(".pdf")
    async with AsyncSession(engine) as session:
        # The look that decides. Counting and adding the job are one transaction under a lock per
        # user, so uploads sent at the same moment cannot all see the last free place.
        await lock_uploads(session, owner)
        try:
            await _refuse_over_limit(session, owner, limit)
        except HTTPException:
            await session.rollback()  # let go of the lock before the slower call to the store
            await storage.delete(key)
            raise
        book = Book(
            id=book_id,
            owner_id=owner,
            title=(title or fallback).strip() or fallback,
            author=author,
            language=language,
            storage_key=key,
            page_count=pages,
        )
        job = IngestionJob(book_id=book_id)
        session.add_all([book, job])
        await session.flush()
        job_id = job.id
        await session.commit()
        await session.refresh(book)
        out = BookOut.model_validate(book, from_attributes=True)
    await hand_to_worker(queue, job_id)
    return UploadedBook(book=out, job_id=job_id)


@router.get("")
async def list_books(
    owner: Owner, engine: Annotated[AsyncEngine, Depends(_engine)]
) -> list[BookOut]:
    """The caller's books, newest first."""
    async with AsyncSession(engine) as session:
        books = (
            await session.scalars(
                select(Book).where(Book.owner_id == owner).order_by(Book.created_at.desc())
            )
        ).all()
    return [BookOut.model_validate(b, from_attributes=True) for b in books]


@router.get("/{book_id}")
async def get_book(
    book_id: uuid.UUID, owner: Owner, engine: Annotated[AsyncEngine, Depends(_engine)]
) -> BookOut:
    """One of the caller's books. Another owner's book is 404, the same as a missing one."""
    async with AsyncSession(engine) as session:
        book = await session.scalar(select(Book).where(Book.id == book_id, Book.owner_id == owner))
    if book is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "book not found")
    return BookOut.model_validate(book, from_attributes=True)


@router.delete("/{book_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_book(
    book_id: uuid.UUID,
    owner: Owner,
    engine: Annotated[AsyncEngine, Depends(_engine)],
    storage: Annotated[ObjectStorage, Depends(_storage)],
    vectors: Annotated[VectorIndex | None, Depends(_vector_index)],
) -> Response:
    """Delete one of the caller's books with its sections, chunks and jobs, and its PDF."""
    async with AsyncSession(engine) as session:
        # One statement, filtered by owner: another owner's book is not touched and is 404.
        key = await session.scalar(
            delete(Book)
            .where(Book.id == book_id, Book.owner_id == owner)
            .returning(func.coalesce(Book.storage_key, ""))
        )
        await session.commit()
    if key is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "book not found")
    if vectors is not None:
        # The book is gone once Postgres has committed, so no trouble here may fail the request.
        try:
            async with asyncio.timeout(_VECTOR_DELETE_TIMEOUT):
                await vectors.delete_book(book_id)
        except Exception as e:
            log.warning("vectors of deleted book %s are left in Qdrant: %r", book_id, e)
    if key:
        await storage.delete(key)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
