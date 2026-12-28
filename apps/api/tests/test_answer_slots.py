import asyncio
import logging
from collections.abc import AsyncIterator, Iterator

import pytest
import redis
from testcontainers.community.redis import RedisContainer
from throwaway_db import redis_container as start_redis

from book_rag_api import rate_limit
from book_rag_api.answer_slots import AnswerSlots, PlaceResponse, build_answer_slots


async def test_takes_places_up_to_the_limit_and_gives_them_back() -> None:
    slots = AnswerSlots(2, wait=0, max_waiting=0)
    first = await slots.take()
    assert first is not None and await slots.take() is not None
    assert await slots.take() is None

    slots.give_back(first)
    slots.give_back(first)  # twice does no harm
    assert await slots.take() is not None
    assert await slots.take() is None


async def test_limit_zero_turns_it_off() -> None:
    slots = AnswerSlots(0, wait=0, max_waiting=0)

    assert None not in [await slots.take() for _ in range(100)]


async def test_a_waiting_question_gets_the_place_that_comes_free() -> None:
    slots = AnswerSlots(1, wait=5, max_waiting=1)
    place = await slots.take()
    assert place is not None
    waiting = asyncio.create_task(slots.take())
    await asyncio.sleep(0.05)
    assert await slots.take() is None  # only one may wait; the next is refused at once

    slots.give_back(place)
    assert await asyncio.wait_for(waiting, timeout=1) is not None


async def test_a_waiting_question_is_refused_when_no_place_comes_free() -> None:
    slots = AnswerSlots(1, wait=0.2, max_waiting=1)
    await slots.take()

    assert await asyncio.wait_for(slots.take(), timeout=1) is None


async def test_place_comes_back_when_the_client_left_before_the_stream_started() -> None:
    slots = AnswerSlots(1, wait=0, max_waiting=0)
    place = await slots.take()
    assert place is not None

    async def events() -> AsyncIterator[str]:
        yield "never sent"

    async def receive() -> dict[str, str]:
        return {"type": "http.disconnect"}

    async def send(message: object) -> None:
        raise OSError("client left")

    with pytest.raises(BaseException):  # noqa: B017 - the server's own error differs by version
        await PlaceResponse(events(), slots, place)({"type": "http"}, receive, send)

    assert slots.in_progress == 0


# --- the count shared by all API copies ---


@pytest.fixture(scope="module")
def redis_container() -> Iterator[RedisContainer]:
    with start_redis() as container:
        yield container


@pytest.fixture
def redis_url(redis_container: RedisContainer, monkeypatch: pytest.MonkeyPatch) -> str:
    # The app gives up on Redis after 0.25 s and then counts per copy. On a busy test machine a
    # healthy Redis can be slower than that, so these tests wait longer (#616).
    monkeypatch.setattr(rate_limit, "REDIS_TIMEOUT_S", 10.0)
    host, port = redis_container.get_container_host_ip(), redis_container.get_exposed_port(6379)
    redis.Redis(host=host, port=int(port)).flushall()
    return f"redis://{host}:{port}/0"


async def test_two_copies_share_the_places_also_at_the_same_moment(redis_url: str) -> None:
    copies = [build_answer_slots(redis_url, 10, wait=0, max_waiting=0) for _ in range(2)]
    places = await asyncio.gather(*(copies[i % 2].take() for i in range(40)))
    assert sum(p is not None for p in places) == 10

    # Whatever is still held at shutdown is given back at once.
    await copies[0].aclose()
    assert await copies[1].take() is not None
    await copies[1].aclose()
    assert redis.Redis.from_url(redis_url).dbsize() == 0


async def test_a_running_answer_keeps_its_place_and_a_crashed_copy_loses_it(
    redis_url: str,
) -> None:
    one, two = (build_answer_slots(redis_url, 1, 0, 0, lease=0.6) for _ in range(2))
    assert await one.take() is not None
    await asyncio.sleep(1)
    assert await two.take() is None  # renewed past the first lease

    one._renewer.cancel()  # type: ignore[attr-defined]
    await asyncio.sleep(0.8)
    assert await two.take() is not None
    await one.aclose()
    await two.aclose()


async def test_a_redis_that_lost_its_data_learns_the_running_answers_again(
    redis_url: str,
) -> None:
    one, two = (build_answer_slots(redis_url, 1, 0, 0, lease=0.6) for _ in range(2))
    await one.take()
    redis.Redis.from_url(redis_url).flushall()
    await asyncio.sleep(0.4)

    assert await two.take() is None
    await one.aclose()
    await two.aclose()


async def test_without_redis_each_copy_counts_alone(caplog: pytest.LogCaptureFixture) -> None:
    slots = build_answer_slots("redis://127.0.0.1:1/0", 2, wait=0, max_waiting=0)
    with caplog.at_level(logging.WARNING):
        places = [await slots.take() for _ in range(3)]
    await slots.aclose()

    assert [p is not None for p in places] == [True, True, False]
    assert len(caplog.records) == 1
