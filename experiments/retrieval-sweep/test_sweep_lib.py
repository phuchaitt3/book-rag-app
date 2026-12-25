"""uv run --with numpy pytest experiments/retrieval-sweep/test_sweep_lib.py"""

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sweep_lib as s

from book_rag.chunking import chunk_book
from book_rag.parsing import PageText, ParsedBook, Section


def test_halves_are_equal_repeatable_and_keep_a_source_together() -> None:
    a = s.halves(list(range(208)))
    assert a.sum() == 104
    assert (a == s.halves(list(range(208)))).all()
    pairs = s.halves([i // 2 for i in range(8)])
    assert (pairs[::2] == pairs[1::2]).all() and pairs.sum() == 4


def test_fuse_uses_k_and_the_candidate_limit() -> None:
    vector, text = [1, 2, 3], [3, 4, 5]
    assert s.fuse(vector, text, s.Config(3, 60))[0] == 3
    assert s.fuse(vector, text, s.Config(1, 60)) == [1, 3]
    # First in one list, or second and third in two: only a small k prefers the single first place.
    vector, text = [9, 1, 2], [8, 7, 1]
    assert s.fuse(vector, text, s.Config(3, 60))[0] == 1
    assert s.fuse(vector, text, s.Config(3, 0))[0] == 9


def test_rerank_keeps_the_tail_in_fused_order() -> None:
    assert s.rerank([1, 2, 3, 4], 2, {1: 0.1, 2: 0.9}.__getitem__) == [2, 1, 3, 4]


def test_ties_prefer_fewer_changes_then_the_smaller_depth_then_fewer_candidates() -> None:
    rows, same = np.ones(4, dtype=bool), np.ones(4)
    today = s.TODAY["on"]
    grid = [s.Config(c, k, d) for c in s.CANDIDATES for k in s.RRF_K for d in s.DEPTHS]
    ties = s.config_ties(today)
    assert s.best({c: same for c in grid}, rows, ties)[0] == today
    del grid[grid.index(today)]
    assert s.best({c: same for c in grid}, rows, ties)[0] == s.Config(30, 60, 5)
    better = {c: same * (c.depth == 40) for c in grid}
    assert s.best(better, rows, ties)[0] == s.Config(30, 60, 40)


def test_equal_sizes_prefer_today_then_the_nearest() -> None:
    rows, same = np.ones(4, dtype=bool), np.ones(4)
    order = s.best({z: same for z in s.SIZES}, rows, s.size_ties(s.Size()))
    assert [z.name for z in order[:4]] == ["1200/150", "1200/0", "1200/150 always", "900/110"]
    assert [z.depth for z in s.SIZES[:2]] == [40, 27]


def test_two_way_reports_each_choice_on_the_other_half() -> None:
    half = np.array([True] * 50 + [False] * 50)
    today, other = s.Config(), s.Config(50, 60)
    # The other value is better only in A, so choosing on A gains nothing on B.
    hits = {today: np.zeros(100), other: half.astype(float)}
    got = s.two_way(hits, half, today, s.config_ties(today))
    assert got["chosen on A"]["candidates"] == 50 and got["chosen on B"]["candidates"] == 30
    assert got["held-out gain"]["diff"] == 0 and not got["adopt"]
    hits[other] = np.ones(100)
    assert s.two_way(hits, half, today, s.config_ties(today))["adopt"]


def test_cheaper_counts_lost_questions_only() -> None:
    today = s.Config()
    hits = {
        today: np.array([1, 1, 0]),
        s.Config(10): np.array([0, 1, 1]),
        s.Config(20): np.array([1, 1, 1]),
    }
    assert list(s.cheaper(hits, today).values()) == [1, 0]


def test_best_case_counts_sure_losses_and_ignores_unknown_ones() -> None:
    half = np.array([True] * 104 + [False] * 104)
    today = np.ones(208)
    today[[0, 1, 2, 104, 105]] = 0
    wins = np.ones(208)
    got = s.best_case({"today": today, "x": wins}, today, half)
    assert (got["won at most"], got["lost at least"], got["stop"]) == (5, 0, False)
    unknown = np.where(today == 1, np.nan, 1.0)  # nothing scored but the missed questions
    assert s.best_case({"today": today, "x": unknown}, today, half) == got
    unknown[200] = 0  # one sure loss, in B: the best left is 5 won and 1 lost
    got = s.best_case({"today": today, "x": unknown}, today, half)
    assert (got["won at most"], got["lost at least"], got["stop"]) == (5, 1, True)


def test_smallest_near_20() -> None:
    assert s.smallest_near_20({3: 0.90, 6: 0.95, 11: 0.96, 20: 0.96}) == 6


def test_nearest_length() -> None:
    assert s.nearest_length([0, 1, 2], [100, 100, 100], 160) == [0, 1]
    assert s.nearest_length([0, 1, 2], [100, 100, 100], 10) == [0]


def _book() -> ParsedBook:
    lengths = (5, 20, 60, 8, 70, 3, 100, 90, 12, 4) * 3
    words = [f"no{i} " + ("ab " * n).strip() + "." for i, n in enumerate(lengths)]
    pages = tuple(PageText(i, w) for i, w in enumerate(words))
    return ParsedBook("b", len(pages), (Section("s", "s", 1, pages),))


def test_chunk_texts_equals_the_apps_chunker() -> None:
    book = _book()
    for size, overlap in ((300, 40), (600, 75), (600, 0)):
        app = [c.text for c in chunk_book(book, size, overlap)]
        assert [c["text"] for c in s.chunk_texts(book, s.Size(size, overlap))] == app


def test_always_repeats_the_last_sentence_when_it_fits() -> None:
    texts = [c["text"] for c in s.chunk_texts(_book(), s.Size(600, 0, True))]
    plain = [c["text"] for c in s.chunk_texts(_book(), s.Size(600, 0))]
    assert len(set(texts)) == len(texts) and all(len(t) <= 600 for t in texts)
    assert sum(map(len, texts)) > sum(map(len, plain))
