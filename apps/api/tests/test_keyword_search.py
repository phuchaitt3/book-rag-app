"""Keyword search in Qdrant (ADR 0023): the words of chunks and questions, and what is found. Needs
Docker."""

from collections.abc import AsyncIterator
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, text
from test_chat import database_url  # noqa: F401
from test_vector_index import Sessions, add_book, copy, sessions  # noqa: F401
from testcontainers.core.container import DockerContainer
from throwaway_db import qdrant_url

from book_rag_api.lexical import words_of_chunk
from book_rag_api.models import Chunk
from book_rag_api.retrieval import QdrantChunkSearcher
from book_rag_api.vector_index import COLLECTION, VectorIndex, VectorIndexUnavailable

OWNER = "a"
TEXTS = [
    # Common words repeated, no rare word.
    "của của của là là là và và và có có có",
    "Vua Gia Long lập ra triều Nguyễn và là vua đầu tiên",
    "Thành phố Huế là kinh đô của triều Nguyễn",
    "Sông Hương chảy qua Huế",
    "Lễ hội Huế diễn ra của mỗi năm và là dịp lớn",
]
SPECIAL = "Ông O'Brien đọc sách ở c:\\temp\\file và nói 'xin chào' với zebra"


@pytest.fixture
async def index(qdrant: DockerContainer) -> AsyncIterator[VectorIndex]:
    """An empty collection: the word statistics are those of all chunks in it."""
    index = VectorIndex(qdrant_url(qdrant))
    await index._client.delete_collection(COLLECTION)
    await index.ensure()
    await index.ensure()  # a second call finds both indexes there
    yield index
    await index.aclose()


class Search:
    def __init__(self, sessions: Sessions, index: VectorIndex) -> None:  # noqa: F811
        self.sessions, self.index = sessions, index

    async def add(self, texts: list[str], owner: str = OWNER) -> UUID:
        book = await add_book(self.sessions, owner, texts)
        await copy(self.sessions, self.index, book)
        return book

    async def __call__(self, books: list[UUID], query: str, limit: int = 30) -> list[str]:
        found = await QdrantChunkSearcher(self.sessions, self.index).text_search(
            books, query, limit, owner_id=OWNER
        )
        return [c.text for c in found]


@pytest.fixture
def search(sessions: Sessions, index: VectorIndex) -> Search:  # noqa: F811
    return Search(sessions, index)


async def test_the_words_of_a_chunk(sessions: Sessions) -> None:  # noqa: F811
    book = await add_book(sessions, OWNER, ["Lý Bí", "...", "học sinh học, học sinh"])
    async with sessions() as session:
        words = await session.scalars(
            select(words_of_chunk()).where(Chunk.book_id == book).order_by(Chunk.ordinal)
        )
        assert [sorted(w.split()) for w in words] == [
            ["bí", "lý", "lýqxqbí"],
            [],
            # Each as often as it stands there.
            ["học"] * 3 + ["họcqxqhọc"] + ["họcqxqsinh"] * 2 + ["sinh"] * 2 + ["sinhqxqhọc"],
        ]


async def test_words_too_long_for_postgres_are_left_out(search: Search) -> None:
    """A text of 2- or 3-byte letters without spaces used to make the upload fail (#505)."""
    book = await search.add(["漢" * 1200 + " zebra", "é" * 700 + " " + "é" * 400 + " lion"])
    assert len(await search([book], "zebra")) == 1
    assert len(await search([book], "lion")) == 1
    assert await search([book], "漢" * 1200) == []


async def test_pairs_of_neighbouring_words_have_positions(
    sessions: Sessions,  # noqa: F811
) -> None:
    async with sessions() as session:
        got = await session.scalar(text("SELECT bigram_tsvector('Học sinh học, học sinh')::text"))
        assert got == "'học học':3 'học sinh':1,4 'sinh học':2"
        assert await session.scalar(text("SELECT bigram_tsvector('một')::text")) == ""


async def test_finds_chunks_with_any_word_of_the_question(search: Search) -> None:
    book = await search.add(TEXTS)
    assert set(await search([book], "Nguyễn hoặc Hương")) == {TEXTS[1], TEXTS[2], TEXTS[3]}
    assert await search([book], "của là")  # only common words
    assert await search([book], "zzzzqq") == []
    assert await search([book], "?!") == []
    assert set(await search([book], "Huế') | !x & 'a\b http://a.b/c:d")) == set(TEXTS[2:])


async def test_ranks_the_rare_word_above_repeated_common_words(search: Search) -> None:
    book = await search.add(TEXTS)
    found = await search([book], "Ai là vua đầu tiên của triều Nguyễn?", 5)
    assert found[0] == TEXTS[1]
    assert TEXTS[0] not in found[:2]


async def test_ranks_the_neighbouring_pair_before_the_scattered_words(search: Search) -> None:
    pair, scattered = "Vua Gia Long lập ra triều", "Gia đình nhà Nguyễn ở Long An"
    book = await search.add([*TEXTS, scattered, pair])
    found = await search([book], "Gia Long", 5)
    assert set(found[:2]) == {pair, TEXTS[1]}
    assert found[2] == scattered


async def test_ranks_a_short_chunk_above_a_long_one_with_the_same_word_count(
    search: Search,
) -> None:
    long_text = "Huế " + " ".join(f"từ{i}" for i in range(40))
    book = await search.add([long_text, "Huế đẹp lắm", "Sông Hương chảy qua"])
    assert await search([book], "Huế", 3) == ["Huế đẹp lắm", long_text]


async def test_other_books_do_not_push_out_a_match(search: Search) -> None:
    """Their chunks share the index and rank higher, but only the chosen books are searched."""
    mine = await search.add([SPECIAL, "trời mưa ở làng, sông dâng cao và gió thổi suốt đêm"])
    more = await search.add(TEXTS)
    theirs = await search.add(["trời mưa"] * 200, owner="b")
    assert len(await search([mine], "trời mưa")) == 1
    assert await search([theirs], "trời mưa") == []  # not this owner's
    assert set(await search([mine, more], "zebra Hương")) == {SPECIAL, TEXTS[3]}
    # A question may have many words and any character.
    many = " ".join(f"w{i}" for i in range(100))
    for question in (f"{many} zebra", "c:\\temp\\file", "O'Brien 'xin chào' & (với | !x):*"):
        assert SPECIAL in await search([mine], question), question


async def test_a_lost_collection_is_unavailable(index: VectorIndex) -> None:
    await index._client.delete_collection(COLLECTION)
    with pytest.raises(VectorIndexUnavailable):
        await index.keyword_search([uuid4()], "rivers", 5)
