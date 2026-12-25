"""One test per safety rule of the cache comparison (#513, experiments/cache/PREREG-513.md)."""

import asyncio
import importlib.util
from collections.abc import AsyncIterator
from pathlib import Path
from types import ModuleType
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from test_chat import database_url, event_loop_policy  # noqa: F401

from book_rag.providers import LLM, Message
from book_rag.retrieval import RetrievedChunk
from book_rag_api.models import Book, IngestionJob
from book_rag_api.routers.chat import answer_events

ROOT = Path(__file__).resolve().parents[3]


def _load() -> ModuleType:
    path = ROOT / "experiments" / "cache" / "cachelib.py"
    spec = importlib.util.spec_from_file_location("cache_rules", path)
    assert spec is not None
    assert spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


rules = _load()

BOOK, JOB = uuid4(), uuid4()
SETTINGS: dict[str, object] = {
    "embedding_model": "bge-m3",
    "reranker": "none",
    "rerank_depth": 20,
    "top_k": 6,
    "abstain_below": 0.0299,
    "llm_model": "qwen2.5:0.5b-instruct",
    "prompt": "v1",
}
KINDS = ["vector", "search", "answer"]


def key(kind: str = "answer", **changed: Any) -> str | None:
    args: dict[str, Any] = {
        "owner": "a",
        "jobs": {BOOK: (JOB, "succeeded")},
        "settings": SETTINGS,
        "wording": "Ai lập nhà Lý?",
    }
    result: str | None = rules.cache_key(kind, **{**args, **changed})
    return result


@pytest.mark.parametrize("kind", KINDS)
def test_another_owner_never_shares_an_item(kind: str) -> None:
    assert key(kind) == key(kind)
    assert key(kind) != key(kind, owner="b")


@pytest.mark.parametrize("kind", ["search", "answer"])
def test_a_reindexed_book_or_another_book_set_misses(kind: str) -> None:
    assert key(kind) != key(kind, jobs={BOOK: (uuid4(), "succeeded")})
    assert key(kind) != key(kind, jobs={BOOK: (JOB, "succeeded"), uuid4(): (JOB, "succeeded")})


def test_the_order_of_the_books_does_not_matter() -> None:
    other = uuid4()
    jobs = {BOOK: (JOB, "succeeded"), other: (JOB, "succeeded")}
    assert key(jobs=jobs) == key(jobs=dict(reversed(jobs.items())))


@pytest.mark.parametrize("status", ["queued", "running", "failed"])
def test_a_book_that_is_not_ready_is_never_cached(status: str) -> None:
    assert key(jobs={BOOK: (JOB, status)}) is None


@pytest.mark.parametrize("kind", KINDS)
def test_every_setting_that_changes_the_result_is_in_the_key(kind: str) -> None:
    for name in rules.SETTINGS_IN_KEY[kind]:
        assert key(kind) != key(kind, settings={**SETTINGS, name: "changed"}), name
        with pytest.raises(KeyError):
            key(kind, settings={k: v for k, v in SETTINGS.items() if k != name})


def test_an_answer_with_earlier_turns_is_not_cached() -> None:
    assert key(has_history=True) is None
    assert key("search", has_history=True) is not None  # its wording holds the earlier question


def test_only_spacing_and_unicode_form_count_as_the_same_wording() -> None:
    assert key(wording="  Ai lập   nhà Lý? ") == key()
    assert key(wording="Ai lập nhà Trần?") != key()


async def test_a_new_job_or_a_deleted_book_is_seen_by_the_next_request(
    database_url: str,  # noqa: F811
) -> None:
    engine = create_async_engine(database_url)
    owner, book_id = f"o-{uuid4()}", uuid4()

    async def current(asker: str = owner) -> str | None:
        async with AsyncSession(engine) as session:
            jobs = await rules.latest_jobs(session, asker, [book_id])
        return None if jobs is None else key(jobs=jobs)

    async def add(row: object) -> None:
        async with AsyncSession(engine) as session, session.begin():
            session.add(row)

    await add(Book(id=book_id, title="T", owner_id=owner))
    await add(IngestionJob(book_id=book_id, status="succeeded"))
    first = await current()
    assert first is not None
    assert await current() == first
    assert await current("someone else") is None
    await add(IngestionJob(book_id=book_id, status="succeeded"))
    assert await current() not in (None, first)
    async with AsyncSession(engine) as session, session.begin():
        await session.execute(delete(Book).where(Book.id == book_id))
    assert await current() is None
    await engine.dispose()


class ScriptedLLM(LLM):
    def __init__(self, fails: bool) -> None:
        self._fails = fails

    async def stream(self, messages: Any) -> AsyncIterator[str]:
        assert all(isinstance(m, Message) for m in messages)
        yield "Lý "
        if self._fails:
            raise RuntimeError("model gone")
        yield "Công Uẩn [1]"


def events(fails: bool) -> AsyncIterator[str]:
    chunk = RetrievedChunk(id=uuid4(), text="t", page=1, section_path="s", score=1.0)
    book = Book(id=uuid4(), title="T", owner_id="a")
    return answer_events(ScriptedLLM(fails), book, "q", [chunk])


async def test_a_finished_answer_is_replayed_as_it_was_sent() -> None:
    store = rules.MemoryStore()
    sent = [e async for e in rules.stream_and_store(events(fails=False), store, "k")]
    assert rules.unpack_events(await store.get("k")) == sent


async def test_a_failed_or_cut_off_answer_is_not_stored() -> None:
    store = rules.MemoryStore()
    sent = [e async for e in rules.stream_and_store(events(fails=True), store, "k")]
    assert sent[-1].startswith("event: error")
    cut_off = rules.stream_and_store(events(fails=False), store, "k")
    await anext(cut_off)
    await cut_off.aclose()
    assert await store.get("k") is None


class BrokenStore:
    def __init__(self, delay: float) -> None:
        self._delay = delay

    async def get(self, key: str) -> bytes | None:
        await asyncio.sleep(self._delay)
        raise ConnectionError("store down")

    async def set(self, key: str, value: bytes) -> None:
        await self.get(key)


@pytest.mark.parametrize("delay", [0.0, 60.0])
async def test_a_store_that_is_down_or_slow_counts_as_a_miss(delay: float) -> None:
    store = rules.BoundedStore(BrokenStore(delay))
    async with asyncio.timeout(5):
        assert await store.get("k") is None
        await store.set("k", b"v")
    assert store.failures == 2
    assert rules.STORE_TIMEOUT_S == 0.05


async def test_nothing_lives_longer_than_a_day(monkeypatch: pytest.MonkeyPatch) -> None:
    now = 1000.0
    monkeypatch.setattr(rules.time, "monotonic", lambda: now)
    store = rules.MemoryStore()
    await store.set("k", b"v")
    now += 24 * 3600 - 1
    assert await store.get("k") == b"v"
    now += 2
    assert await store.get("k") is None


def test_search_results_come_back_unchanged() -> None:
    chunks = [
        RetrievedChunk(uuid4(), "Đời nhà Lý", 3, "Quyển I", UUID(int=7), 0.71, True),
        RetrievedChunk(uuid4(), "x", None, None, None, 0.1),
    ]
    assert rules.unpack_chunks(rules.pack_chunks(chunks)) == chunks
