import far_lib as f
import numpy as np

SECTIONS = ["a", "a", "a", "b", "b"]
LENGTHS = [10, 10, 10, 10, 10]


def test_neighbours_stay_in_the_section() -> None:
    assert f.neighbours(2, SECTIONS) == [2, 1]
    assert f.neighbours(3, SECTIONS) == [3, 4]
    assert f.neighbours(0, SECTIONS) == [0, 1]


def test_expand_keeps_each_chunk_once_and_the_best_hit_first() -> None:
    assert f.expand([1, 2], SECTIONS) == [1, 0, 2]


def test_same_size_arms_respect_the_budget() -> None:
    assert f.expand_within([1, 4], SECTIONS, LENGTHS, 50) == [1, 0, 2, 4, 3]
    assert f.expand_within([1, 4], SECTIONS, LENGTHS, 40) == [1, 0, 2]
    assert f.expand_within([1, 4], SECTIONS, LENGTHS, 5) == [1, 0, 2]  # never less than one hit
    assert f.longest_within([4, 3, 2, 1], LENGTHS, 30, at_least=1) == [4, 3, 2]
    assert f.longest_within([4, 3, 2, 1], LENGTHS, 0, at_least=2) == [4, 3]


def test_recall_counts_any_copy() -> None:
    assert f.recall([1, 2], [[2, 9], [7]]) == 0.5


def test_paired_difference() -> None:
    r = f.paired(np.array([1, 1, 0, 1]), np.array([0, 1, 1, 0]))
    assert (r["diff"], r["better"], r["worse"]) == (25.0, 2, 1)


def test_where_is_names_the_nearest_place() -> None:
    texts = ["x", "ly", "y", "tran", "z"]
    assert f.where_is("ly", {1}, texts, SECTIONS) == "gold chunk"
    assert f.where_is("ly", {2}, texts, SECTIONS) == "neighbour"
    assert f.where_is("tran", {0}, texts, SECTIONS) == "elsewhere"
    assert f.where_is("le", {0}, texts, SECTIONS) == "not in the book"
