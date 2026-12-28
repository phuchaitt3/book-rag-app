"""Keyword search in Qdrant behind the `keyword_store` setting (ADR 0022, 0023). Needs
Docker (a Postgres and a Qdrant container)."""

from collections.abc import AsyncIterator
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import select
from test_books import database_url  # noqa: F401
from test_vector_index import Sessions, add_book, qdrant, question, sessions  # noqa: F401
from testcontainers.core.container import DockerContainer
from throwaway_db import qdrant_url

from book_rag_api.config import Settings
from book_rag_api.lexical import words_of_chunk
from book_rag_api.models import Chunk
from book_rag_api.retrieval import QdrantChunkSearcher, SqlChunkSearcher
from book_rag_api.vector_index import KEYWORD_COLLECTION, VectorIndex, VectorIndexUnavailable
from book_rag_worker.config import WorkerSettings

TEXTS = [
    "Hai Bà Trưng khởi nghĩa ở Giao-châu năm 40",
    "Giao châu thuộc nhà Hán, rivers and mountains",
    "Lý Bí lập nước Vạn Xuân",
    "Ngô Quyền đánh quân Nam Hán trên sông Bạch Đằng",
    "mountains stand over the rivers",
    "nothing in common",
]
QUERIES = ["Giao-châu", "sông Bạch Đằng", "Rivers and Mountains", "Lý Bí", "nước", "chữ không có"]


@pytest.fixture
async def index(qdrant: DockerContainer) -> AsyncIterator[VectorIndex]:  # noqa: F811
    index = VectorIndex(qdrant_url(qdrant), keywords=True)
    await index._client.delete_collection(KEYWORD_COLLECTION)
    await index.ensure()
    await index.ensure()  # a second call finds both indexes there
    yield index
    await index.aclose()


async def copy_with_words(sessions: Sessions, index: VectorIndex, book_id: UUID) -> None:  # noqa: F811
    async with sessions() as session:
        rows = (
            await session.execute(
                select(Chunk.id, Chunk.embedding, words_of_chunk().label("words")).where(
                    Chunk.book_id == book_id
                )
            )
        ).all()
    await index.upsert(
        book_id, [r.id for r in rows], [r.embedding for r in rows], [r.words for r in rows]
    )


async def test_the_words_leave_out_the_marker_of_the_book(sessions: Sessions) -> None:  # noqa: F811
    book = await add_book(sessions, "o", ["Lý Bí", "..."])
    async with sessions() as session:
        words = await session.scalars(
            select(words_of_chunk()).where(Chunk.book_id == book).order_by(Chunk.ordinal)
        )
        assert [sorted(w.split()) for w in words] == [["bí", "lý", "lýqxqbí"], []]


async def test_finds_the_same_chunks_as_postgres(
    sessions: Sessions,  # noqa: F811
    index: VectorIndex,
) -> None:
    mine, more = await add_book(sessions, "a", TEXTS), await add_book(sessions, "a", TEXTS[:2])
    theirs = await add_book(sessions, "b", TEXTS)
    for book in (mine, more, theirs):
        await copy_with_words(sessions, index, book)
    in_qdrant = QdrantChunkSearcher(sessions, index)
    in_postgres = SqlChunkSearcher(sessions)
    for books in ([mine], [mine, more]):
        for query in QUERIES:
            got = await in_qdrant.text_search(books, query, 30, owner_id="a")
            expected = await in_postgres.text_search(books, query, 30, owner_id="a")
            assert {c.id for c in got} == {c.id for c in expected}, query
    [best] = await in_qdrant.text_search([mine], "sông Bạch Đằng", 1, owner_id="a")
    assert best.text == TEXTS[3]
    assert await in_qdrant.text_search([theirs], "Lý Bí", 30, owner_id="a") == []
    assert await in_qdrant.text_search([mine], "?!", 30, owner_id="a") == []


async def test_a_lost_collection_is_unavailable(index: VectorIndex) -> None:
    await index._client.delete_collection(KEYWORD_COLLECTION)
    with pytest.raises(VectorIndexUnavailable):
        await index.keyword_search([uuid4()], "rivers", 5)


async def test_words_go_with_the_keyword_collection_only(index: VectorIndex) -> None:
    vector = await question()
    with pytest.raises(ValueError, match="words go with"):
        await index.upsert(uuid4(), [uuid4()], [vector])
    index.keywords = False
    with pytest.raises(ValueError, match="words go with"):
        await index.upsert(uuid4(), [uuid4()], [vector], ["rivers"])


def test_keywords_in_qdrant_need_vectors_there() -> None:
    with pytest.raises(ValidationError, match="needs vector_store"):
        Settings(keyword_store="qdrant", vector_store="postgres")
    assert Settings(keyword_store="qdrant").keyword_store == "qdrant"
    assert Settings().keyword_store == "qdrant"
    # The documented way back names the vectors only, and must still start.
    assert Settings(vector_store="postgres").keyword_store == "postgres"
    assert WorkerSettings().keyword_store == "qdrant"
    # The worker does not follow: it fills the collection the switch will search.
    assert WorkerSettings(vector_store="postgres").keyword_store == "qdrant"
