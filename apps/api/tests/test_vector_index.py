"""Vector search in Qdrant with the owner check in Postgres (ADR 0020), and what happens when
Qdrant is empty, frozen or gone. Needs Docker (a Postgres and a Qdrant container)."""

import asyncio
import random
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from uuid import UUID, uuid4

import grpc
import pytest
from httpx import ASGITransport, AsyncClient
from qdrant_client import models
from redis.asyncio import Redis
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from test_books import FakeStorage, database_url  # noqa: F401
from test_metrics import sample
from testcontainers.core.container import DockerContainer
from throwaway_db import WordIndex, qdrant_url, redis_container, redis_url

from book_rag.providers import FakeEmbedder, FakeLLM, FakeReranker
from book_rag.retrieval import HybridRetriever
from book_rag_api import vector_index
from book_rag_api.auth import DEV_USER_HEADER
from book_rag_api.config import Settings
from book_rag_api.lexical import words_of_chunk
from book_rag_api.main import create_app
from book_rag_api.models import EMBEDDING_DIM, Book, Chunk, IngestionJob
from book_rag_api.retrieval import QdrantChunkSearcher
from book_rag_api.vector_checks import CheckRecord, save_check
from book_rag_api.vector_index import BOOK_ID, WORDS, VectorIndex, VectorIndexUnavailable

TEXTS = [f"passage {i} about rivers" for i in range(12)]

Sessions = async_sessionmaker[AsyncSession]


@pytest.fixture
async def index(qdrant: DockerContainer) -> AsyncIterator[VectorIndex]:
    index = WordIndex(qdrant_url(qdrant))
    await index.ensure()
    yield index
    await index.aclose()


@pytest.fixture
async def sessions(database_url: str) -> AsyncIterator[Sessions]:  # noqa: F811
    engine = create_async_engine(database_url)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def add_book(
    sessions: Sessions,
    owner: str,
    texts: list[str] = TEXTS,
    vectors: list[list[float]] | None = None,
) -> UUID:
    """A finished book, in Postgres only."""
    vectors = vectors or await FakeEmbedder(EMBEDDING_DIM).embed(texts)
    book = Book(id=uuid4(), title="T", owner_id=owner)
    async with sessions.begin() as session:
        session.add(book)
        await session.flush()
        session.add(IngestionJob(book_id=book.id, status="succeeded"))
        session.add_all(
            Chunk(book_id=book.id, ordinal=i, text=t, page=i + 1, section_path="S", embedding=v)
            for i, (t, v) in enumerate(zip(texts, vectors, strict=True))
        )
    return book.id


async def copy(sessions: Sessions, index: VectorIndex, book_id: UUID) -> None:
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


async def question(text: str = TEXTS[3]) -> list[float]:
    [vector] = await FakeEmbedder(EMBEDDING_DIM).embed([text])
    return vector


async def answers_again(index: VectorIndex, within: float) -> float:
    """Seconds until a search works, asking all the time; fails after `within`."""
    started = time.monotonic()
    vector = await question()
    while True:
        try:
            await index.search([uuid4()], vector, 1)
            return time.monotonic() - started
        except VectorIndexUnavailable:
            assert time.monotonic() - started < within, "Qdrant is back but not found"
            await asyncio.sleep(0.1)


@asynccontextmanager
async def app_client(
    database_url: str,  # noqa: F811
    qdrant: DockerContainer,
    owner: str,
    redis_url: str | None = None,
) -> AsyncIterator[tuple[AsyncClient, FakeStorage]]:
    storage = FakeStorage()
    app = create_app(
        Settings(
            environment="test",
            database_url=database_url,
            qdrant_url=qdrant_url(qdrant),
            redis_url=redis_url,
        ),
        storage=storage,
        llm=FakeLLM("ok [1]"),
        embedder=FakeEmbedder(EMBEDDING_DIM),
    )
    async with (
        app.router.lifespan_context(app),
        AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
            headers={DEV_USER_HEADER: owner},
        ) as client,
    ):
        yield client, storage


async def test_finds_the_same_chunks_in_the_same_order_as_postgres(
    sessions: Sessions, index: VectorIndex
) -> None:
    # Random vectors: those of the fake embedder are often equally far away, in any order.
    rng = random.Random(1)
    books = [
        await add_book(
            sessions, "o", vectors=[[rng.gauss(0, 1) for _ in range(EMBEDDING_DIM)] for _ in TEXTS]
        )
        for _ in range(3)
    ]
    for book in books:
        await copy(sessions, index, book)
    vector = [rng.gauss(0, 1) for _ in range(EMBEDDING_DIM)]
    found = await QdrantChunkSearcher(sessions, index).vector_search(
        books[:2], vector, 10, owner_id="o"
    )
    assert len(found) == 10
    async with sessions() as session:
        expected = await session.scalars(
            select(Chunk.id)
            .where(Chunk.book_id.in_(books[:2]))
            .order_by(Chunk.embedding.cosine_distance(vector))
            .limit(10)
        )
        assert [c.id for c in found] == list(expected)


async def test_a_search_does_not_load_the_vectors(sessions: Sessions, index: VectorIndex) -> None:
    """Nothing reads them, and they were over half of the app's work per search (#506)."""
    book = await add_book(sessions, "o")
    await copy(sessions, index, book)
    statements: list[str] = []
    engine = sessions.kw["bind"].sync_engine
    event.listen(engine, "before_cursor_execute", lambda *args: statements.append(args[2]))
    await QdrantChunkSearcher(sessions, index).vector_search(
        [book], await question(), 2, owner_id="o"
    )
    [load] = [s for s in statements if "FROM chunks" in s]
    assert "chunks.text" in load
    assert "embedding" not in load


async def test_both_searches_together_return_only_the_chosen_books(
    sessions: Sessions, index: VectorIndex
) -> None:
    """Three books hold the same passages; a search over two of them never returns the third's."""
    books = [await add_book(sessions, "o") for _ in range(3)]
    for book in books:
        await copy(sessions, index, book)
    retriever = HybridRetriever(
        QdrantChunkSearcher(sessions, index), FakeEmbedder(EMBEDDING_DIM), FakeReranker()
    )
    chosen = [books[0], books[2]]
    found = await retriever.retrieve(chosen, TEXTS[3], owner_id="o", top_k=2)
    assert [c.text for c in found] == [TEXTS[3]] * 2
    assert {c.book_id for c in found} == set(chosen)


async def test_small_selections_are_compared_exactly_and_large_ones_use_the_graph(
    sessions: Sessions, index: VectorIndex, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The graph misses chunks of small books, so the choice depends on all books together."""
    books = [await add_book(sessions, "o") for _ in range(2)]
    for book in books:
        await copy(sessions, index, book)
    asked: list[bool | None] = []
    query = index._client.query_points

    async def spy(*args: Any, **kwargs: Any) -> Any:
        asked.append(kwargs["search_params"].exact)
        return await query(*args, **kwargs)

    monkeypatch.setattr(index._client, "query_points", spy)
    monkeypatch.setattr(vector_index, "EXACT_CHUNKS", len(TEXTS))
    vector = await question()
    assert len(await index.search(books[:1], vector, 30)) == len(TEXTS)
    assert len(await index.search(books, vector, 30)) == 2 * len(TEXTS)
    assert asked == [True, False]


async def test_only_the_owners_chunks_come_back(sessions: Sessions, index: VectorIndex) -> None:
    mine, theirs = await add_book(sessions, "a"), await add_book(sessions, "b")
    await copy(sessions, index, mine)
    await copy(sessions, index, theirs)
    searcher, vector = QdrantChunkSearcher(sessions, index), await question()
    both = await searcher.vector_search([mine, theirs], vector, 30, owner_id="a")
    assert len(both) == len(TEXTS)
    assert {c.book_id for c in both} == {mine}
    assert await searcher.vector_search([theirs], vector, 30, owner_id="a") == []


async def test_a_point_without_a_chunk_in_postgres_is_skipped(
    sessions: Sessions, index: VectorIndex
) -> None:
    book = await add_book(sessions, "o")
    vector = await question()
    await index.upsert(book, [uuid4()], [vector])  # the best match there is
    searcher = QdrantChunkSearcher(sessions, index)
    # Nothing but leftovers: an empty answer would say "no passages match".
    with pytest.raises(VectorIndexUnavailable, match="no vector of these books"):
        await searcher.vector_search([book], vector, 5, owner_id="o")
    await copy(sessions, index, book)
    found = await searcher.vector_search([book], vector, 5, owner_id="o")
    assert found[0].text == TEXTS[3]
    assert len(found) == 4  # the leftover used one of the five places


async def test_a_book_without_chunks_gives_an_empty_answer(
    sessions: Sessions, index: VectorIndex
) -> None:
    book = await add_book(sessions, "o", [])
    searcher = QdrantChunkSearcher(sessions, index)
    assert await searcher.vector_search([book], await question(), 5, owner_id="o") == []


async def test_a_finished_book_that_qdrant_lacks_is_an_error_not_not_found(
    sessions: Sessions,
    index: VectorIndex,
    database_url: str,  # noqa: F811
    qdrant: DockerContainer,
) -> None:
    owner = f"o-{uuid4()}"
    book = await add_book(sessions, owner)
    async with app_client(database_url, qdrant, owner) as (client, _):
        asked = {"question": TEXTS[3]}
        refused = await client.post(f"/books/{book}/chat", json=asked)
        assert refused.status_code == 503
        assert "search is unavailable" in refused.json()["detail"]
        await copy(sessions, index, book)
        assert (await client.post(f"/books/{book}/chat", json=asked)).status_code == 200


async def test_a_missing_collection_is_an_error(
    sessions: Sessions, qdrant: DockerContainer
) -> None:
    index = VectorIndex(qdrant_url(qdrant), "never-created")
    try:
        with pytest.raises(VectorIndexUnavailable, match="NOT_FOUND"):
            await index.search([uuid4()], await question(), 5)
    finally:
        await index.aclose()


async def test_a_wrong_request_is_not_reported_as_an_outage(index: VectorIndex) -> None:
    """Trying again for minutes would not help."""
    with pytest.raises(grpc.aio.AioRpcError, match="INVALID_ARGUMENT"):
        await index.upsert(uuid4(), [uuid4()], [[1.0, 2.0]])


async def test_several_processes_can_create_the_collection_at_once(
    qdrant: DockerContainer,
) -> None:
    for round_ in range(5):
        many = [VectorIndex(qdrant_url(qdrant), f"race-{round_}") for _ in range(6)]
        try:
            await asyncio.gather(*(index.ensure() for index in many))
            info = await many[0]._client.get_collection(f"race-{round_}")
            assert BOOK_ID in info.payload_schema
            assert info.config.hnsw_config.full_scan_threshold == vector_index.FULL_SCAN_KB
            words = info.payload_schema[WORDS].params
            assert isinstance(words, models.TextIndexParams)
            assert words.enable_hnsw is False
        finally:
            for index in many:
                await index.aclose()


async def test_ensure_finishes_what_a_dead_process_began(qdrant: DockerContainer) -> None:
    index = VectorIndex(qdrant_url(qdrant), "half")
    try:
        await index.ensure()
        for field in (BOOK_ID, WORDS):
            await index._client.delete_payload_index("half", field)
        assert (await index._client.get_collection("half")).payload_schema == {}
        await index.ensure()
        schema = (await index._client.get_collection("half")).payload_schema
        assert WORDS in schema
        params = schema[BOOK_ID].params
        assert params is not None
        assert params.is_tenant is True
    finally:
        await index.aclose()


async def test_search_works_soon_after_a_killed_qdrant_is_back(
    sessions: Sessions, index: VectorIndex, qdrant: DockerContainer
) -> None:
    book = await add_book(sessions, "o")
    await copy(sessions, index, book)
    searcher, vector = QdrantChunkSearcher(sessions, index), await question()
    qdrant.get_wrapped_container().kill()
    try:
        # Asked all the time and for long enough, so that gRPC's own pauses would have grown.
        down = time.monotonic()
        while time.monotonic() - down < 12:
            asked = time.monotonic()
            with pytest.raises(VectorIndexUnavailable):
                await searcher.vector_search([book], vector, 5, owner_id="o")
            assert time.monotonic() - asked < 4
            await asyncio.sleep(0.2)
    finally:
        qdrant.get_wrapped_container().start()
        qdrant._wait_strategy.wait_until_ready(qdrant)
    assert await answers_again(index, within=4) < 4
    # What Qdrant had confirmed before the kill is still there.
    assert len(await searcher.vector_search([book], vector, 30, owner_id="o")) == len(TEXTS)


async def test_a_frozen_qdrant_is_given_up_after_the_time_limit(
    index: VectorIndex, qdrant: DockerContainer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(vector_index, "SEARCH_TIMEOUT", 1)
    qdrant.get_wrapped_container().pause()
    try:
        with pytest.raises(VectorIndexUnavailable, match="DEADLINE_EXCEEDED"):
            await index.search([uuid4()], await question(), 5)
    finally:
        qdrant.get_wrapped_container().unpause()
    await answers_again(index, within=4)


async def test_deleting_a_book_removes_its_vectors_only(
    sessions: Sessions,
    index: VectorIndex,
    database_url: str,  # noqa: F811
    qdrant: DockerContainer,
) -> None:
    owner = f"o-{uuid4()}"
    gone, kept, other = [await add_book(sessions, o) for o in (owner, owner, "someone")]
    for book in (gone, kept, other):
        await copy(sessions, index, book)
    async with app_client(database_url, qdrant, owner) as (client, _):
        assert (await client.delete(f"/books/{gone}")).status_code == 204
        assert (await client.delete(f"/books/{other}")).status_code == 404
    vector = await question()
    assert await index.search([gone], vector, 30) == []
    assert len(await index.search([kept], vector, 30)) == len(TEXTS)
    assert len(await index.search([other], vector, 30)) == len(TEXTS)


@pytest.mark.parametrize(("stop", "back"), [("kill", "start"), ("pause", "unpause")])
async def test_a_book_can_be_deleted_while_qdrant_is_away(
    stop: str,
    back: str,
    sessions: Sessions,
    index: VectorIndex,
    database_url: str,  # noqa: F811
    qdrant: DockerContainer,
    caplog: pytest.LogCaptureFixture,
) -> None:
    owner = f"o-{uuid4()}"
    book = await add_book(sessions, owner)
    await copy(sessions, index, book)
    async with sessions.begin() as session:
        (await session.get_one(Book, book)).storage_key = "k.pdf"
    async with app_client(database_url, qdrant, owner) as (client, storage):
        storage.objects["k.pdf"] = b"%PDF-"
        getattr(qdrant.get_wrapped_container(), stop)()
        try:
            started = time.monotonic()
            assert (await client.delete(f"/books/{book}")).status_code == 204
            assert time.monotonic() - started < 4
        finally:
            getattr(qdrant.get_wrapped_container(), back)()
        assert (await client.get(f"/books/{book}")).status_code == 404
        assert storage.objects == {}
    assert f"vectors of deleted book {book} are left in Qdrant" in caplog.text
    await answers_again(index, within=15)  # a killed one has to start first
    # Whatever was left there is never shown.
    searcher = QdrantChunkSearcher(sessions, index)
    assert await searcher.vector_search([book], await question(), 5, owner_id=owner) == []


async def test_counts_the_points_of_every_book(
    index: VectorIndex, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = await index.counts()
    vector = await question()
    books = {uuid4(): n for n in (1, 3, 5)}
    for book, n in books.items():
        await index.upsert(book, [uuid4() for _ in range(n)], [vector] * n)
    assert await index.counts() == before | books
    # As many books as the first answer holds, and more than that.
    for first in (len(before) + 3, 1):
        monkeypatch.setattr(vector_index, "COUNTED_BOOKS", first)
        assert await index.counts() == before | books
    gone = next(iter(books))
    await index.delete_book(gone)
    assert gone not in await index.counts()


async def test_metrics_show_the_last_check_of_the_vectors(
    database_url: str,  # noqa: F811
    qdrant: DockerContainer,
) -> None:
    age, books = "vector_index_check_age_seconds", "vector_index_books_out_of_step"
    async with app_client(database_url, qdrant, "o") as (client, _):
        assert age not in (await client.get("/metrics")).text  # no Redis, so nothing to know
    with redis_container() as container:
        url = redis_url(container)
        async with app_client(database_url, qdrant, "o", url) as (client, _):
            text = (await client.get("/metrics")).text
            assert 0 <= sample(text, age) < 60
            assert books not in text  # no check has finished yet
            async with Redis.from_url(url) as redis:
                await save_check(redis, CheckRecord(time.time() - 100, 2))
            text = (await client.get("/metrics")).text
            assert 100 <= sample(text, age) < 160
            assert sample(text, books) == 2


@pytest.mark.parametrize("url", ["qdrant:6334", "", "http://"])
def test_an_address_without_a_host_is_refused(url: str) -> None:
    with pytest.raises(ValueError, match="http://host:6334"):
        VectorIndex(url)
