from accent_metrics import score_page, strip_marks, summarise


def test_a_wrong_mark_is_an_accent_error_and_a_wrong_letter_is_not() -> None:
    row = score_page("Phu-nhân bảo cô", "Phu-nhan bảo cỏ")
    assert (row["distance"], row["distance_no_marks"]) == (2, 0)
    assert (row["words"], row["words_wrong"], row["words_wrong_marks_only"]) == (4, 2, 2)
    row = score_page("bảo cô", "bảo eô")
    assert (row["distance"], row["distance_no_marks"]) == (1, 1)
    assert row["words_wrong_marks_only"] == 0


def test_d_with_stroke_counts_as_a_mark() -> None:
    assert strip_marks("Đường đi") == "Duong di"
    assert score_page("đi", "di")["words_wrong_marks_only"] == 1


def test_a_missing_word_does_not_shift_the_rest() -> None:
    row = score_page("một hai ba bốn", "một ba bón")
    assert (row["words_wrong"], row["words_wrong_marks_only"]) == (2, 1)


def test_summary_is_weighted_by_length() -> None:
    rows = [score_page("à" * 10, "a" * 10), score_page("b" * 30, "b" * 30)]
    summary = summarise(rows)
    assert summary["accent_error_rate"] == summary["cer"] == 0.25
    assert summary["cer_no_marks"] == 0
