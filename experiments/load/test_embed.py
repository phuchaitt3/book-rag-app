"""uv run --frozen --with numpy pytest experiments/load/test_embed.py"""

import numpy as np
import pytest
from embed_api import request, vectors
from embed_same import compare
from embed_servers import judge, pick_size


def row(option: str, wait: float, rate: float, **more: object) -> dict[str, object]:
    base = {"option": option, "uploads_at_once": 4, "disturbed": False, "chunks_per_request": 1}
    return base | {"waits_s": [wait] * 20, "wait_p95_s": wait, "chunks_per_s": rate} | more


def test_vectors_of_one_request_come_back_in_the_order_of_the_texts() -> None:
    reply = {"data": [{"index": 1, "embedding": [2.0]}, {"index": 0, "embedding": [1.0]}]}
    assert vectors("llamacpp", reply) == [[1.0], [2.0]]


def test_cloudflare_takes_the_account_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "acc")
    path, body = request("cloudflare", "@cf/baai/bge-m3", ["x"])
    assert path == "/client/v4/accounts/acc/ai/run/@cf/baai/bge-m3"
    assert body == {"text": ["x"]}
    assert vectors("cloudflare", {"result": {"data": [[1.0]]}}) == [[1.0]]


def test_an_unknown_server_is_refused() -> None:
    with pytest.raises(ValueError, match="unknown server"):
        request("other", "m", ["x"])


def test_judge_pools_the_waits_and_leaves_out_other_steps() -> None:
    rounds = [
        {"rows": [row("A", 0.5, 5.0), row("A", 9.0, 1.0, uploads_at_once=1)]},
        {"rows": [row("A", 9.0, 1.0, disturbed=True), row("A", 0.6, 4.0)]},
        {"rows": [row("A", 0.6, 4.6), row("B1", 1.5, 9.0)]},
    ]
    verdicts = judge(rounds)
    assert verdicts["A"]["questions"] == 60
    assert (verdicts["A"]["wait_p95_s"], verdicts["A"]["chunks_per_s"]) == (0.6, 4.6)
    assert verdicts["A"]["questions_target"] and verdicts["A"]["uploads_target"]
    assert verdicts["A"]["rounds_disagree"]  # one round is under 4.4 chunks per second
    assert verdicts["B1"]["far_off"] and not verdicts["B1"]["questions_target"]


def test_size_is_the_fastest_within_the_wait_limit() -> None:
    rows = [
        row("s", 0.3, 5.0, chunks_per_request=1),
        row("s", 0.6, 7.0, chunks_per_request=2),
        row("s", 0.9, 9.0, chunks_per_request=4),
    ]
    assert pick_size(rows) == 2
    assert pick_size(rows[2:]) == 4


def test_compare_counts_questions_lost_when_old_and_new_vectors_meet() -> None:
    # The right chunks stand late in the book, so that ties (which go to early ones) do not hit.
    chunks, where = np.eye(30), slice(20, 26)
    gold = [{i} for i in range(20, 26)]
    same = compare((chunks[where], chunks), (chunks[where], chunks), gold)
    assert same["passes"] and same["cosine_min"] == 1.0
    turned = np.roll(chunks, 15, axis=1)  # every new vector points somewhere else
    other = compare((chunks[where], chunks), (turned[where], turned), gold)
    assert not other["passes"]
    assert other["new_questions_on_stored_chunks"]["lost"] == 6
    assert other["all_new"]["hit5"] == 6
