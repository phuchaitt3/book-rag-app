"""Accent-error measures for the #342 comparison. Standard library only."""

from __future__ import annotations

import re
import unicodedata


def norm(text: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", text)).strip()


def strip_marks(text: str) -> str:
    """`text` without Vietnamese marks; `đ` becomes `d`. Same rule as `vlm_score.py`."""
    decomposed = unicodedata.normalize("NFD", text.replace("đ", "d").replace("Đ", "D"))
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def distance(a: str, b: str) -> int:
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        current = [i]
        for j, cb in enumerate(b, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (ca != cb)))
        previous = current
    return previous[-1]


def align(a: list[str], b: list[str]) -> list[tuple[str | None, str | None]]:
    """Pairs of a cheapest alignment; `None` marks a missing or an extra word.

    Replacing a word by one with the same letters costs less than any other replacement, so a
    word wrong only in its marks is paired with its own misreading.
    """

    def cost(x: str, y: str) -> float:
        return 0.0 if x == y else 0.5 if strip_marks(x) == strip_marks(y) else 1.0

    table = [[float(j) for j in range(len(b) + 1)]]
    for i, x in enumerate(a, 1):
        row = [float(i)]
        for j, y in enumerate(b, 1):
            row.append(min(table[i - 1][j] + 1, row[j - 1] + 1, table[i - 1][j - 1] + cost(x, y)))
        table.append(row)
    pairs: list[tuple[str | None, str | None]] = []
    i, j = len(a), len(b)
    while i or j:
        if i and j and table[i][j] == table[i - 1][j - 1] + cost(a[i - 1], b[j - 1]):
            i, j = i - 1, j - 1
            pairs.append((a[i], b[j]))
        elif i and table[i][j] == table[i - 1][j] + 1:
            i -= 1
            pairs.append((a[i], None))
        else:
            j -= 1
            pairs.append((None, b[j]))
    return pairs[::-1]


def words(text: str) -> list[str]:
    """Runs of letters, lower case: what a keyword index holds, without punctuation."""
    return re.findall(r"[^\W\d_]+", norm(text).lower())


def score_page(reference: str, hypothesis: str) -> dict[str, int]:
    ref, hyp = norm(reference), norm(hypothesis)
    pairs = align(words(ref), words(hyp))
    return {
        "chars": len(ref),
        "distance": distance(ref, hyp),
        "distance_no_marks": distance(strip_marks(ref), strip_marks(hyp)),
        "words": sum(x is not None for x, _ in pairs),
        "words_wrong": sum(x is not None and x != y for x, y in pairs),
        "words_wrong_marks_only": sum(
            x is not None and y is not None and x != y and strip_marks(x) == strip_marks(y)
            for x, y in pairs
        ),
    }


def summarise(rows: list[dict]) -> dict[str, float | int]:
    total = {k: sum(r[k] for r in rows) for k in rows[0] if isinstance(rows[0][k], int)}
    return {
        "pages": len(rows),
        "cer": total["distance"] / total["chars"],
        "cer_no_marks": total["distance_no_marks"] / total["chars"],
        "accent_error_rate": (total["distance"] - total["distance_no_marks"]) / total["chars"],
        "word_error_rate": total["words_wrong"] / total["words"],
        "mark_only_word_rate": total["words_wrong_marks_only"] / total["words"],
    }
