"""Tests for the invented-text flags (#366). Run: uv run pytest experiments/pages"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from invented_text import duplicates, flag, fold, insertions, words

TRUTH = "Giời đương giữa trưa, nóng như nung như đốt; mấy người đi đường đều tìm bóng cây mà nghỉ."


def flagged(hyp: str, truth: str = TRUTH, min_count: int = 2) -> list[str]:
    return [" ".join(words(hyp)[s:e]) for s, e in flag(truth, hyp, 5, min_count)]


def test_fold_drops_case_and_marks() -> None:
    assert fold("ĐƯỜNG") == "duong"


def test_marks_case_and_punctuation_are_not_differences() -> None:
    assert flagged(TRUTH.upper().replace(",", " -")) == []
    assert flagged(fold(TRUTH)) == []


def test_added_line_is_flagged() -> None:
    assert flagged(f"{TRUTH} Xin cảm ơn bạn đã đọc") == ["Xin cảm ơn bạn đã đọc"]


def test_run_below_the_length_is_not_flagged() -> None:
    assert flagged(f"{TRUTH} xin cảm ơn bạn") == []


def test_repeated_text_is_flagged_once_per_extra_copy() -> None:
    assert flagged(f"{TRUTH} {TRUTH}") == [" ".join(words(TRUTH))]


def test_text_repeated_on_the_page_is_not_flagged() -> None:
    twice = f"{TRUTH} {TRUTH}"
    assert flagged(twice, truth=twice) == []


def test_literal_rule_b_also_flags_a_single_misread() -> None:
    misread = TRUTH.replace("trưa", "xưa")
    assert flagged(misread) == []
    assert flagged(misread, min_count=1) != []


def test_insertions_count_only_added_words() -> None:
    ref = list("abc")
    assert insertions(ref, ref) == 0
    assert insertions(ref, list("axc")) == 0
    assert insertions(ref, list("abyzc")) == 2
    assert insertions(ref, list("ac")) == 0


def test_duplicates_count_each_phrase_after_the_first() -> None:
    line = list("abcde")
    assert duplicates(line) == 0
    assert duplicates(line * 2) == 1  # only abcde comes twice
    assert duplicates(line * 3) == 6
