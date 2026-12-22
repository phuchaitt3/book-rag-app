"""Dictionary correction pass over one configuration's texts (#342, step 3). PROVISIONAL.

Usage: uv run --with wordfreq==3.1.1 python experiments/pages/ocr_accents/correct.py \
         <pages_dir> <vi_VN.dic> <configuration json> <out_json>

`vi_VN.dic` comes from Debian's `hunspell-vi` 1:25.2.3-1 (`apt-get download`, `dpkg-deb -x`).
"""

from __future__ import annotations

import json
import re
import sys
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path

from accent_metrics import align, norm, score_page, strip_marks, summarise, words
from wordfreq import zipf_frequency

WORD = re.compile(r"[^\W\d_]+")


def load(path: Path) -> dict[str, set[str]]:
    """Listed lower-case words, grouped by their letters without marks."""
    groups: dict[str, set[str]] = defaultdict(set)
    for line in path.read_text(encoding="utf-8").splitlines()[1:]:
        word = norm(line.split("/")[0]).lower()
        if WORD.fullmatch(word):
            groups[strip_marks(word)].add(word)
    return groups


def pass_over(text: str, groups: dict[str, set[str]], variant: str) -> str:
    def fix(match: re.Match[str]) -> str:
        word = match.group()
        found = groups.get(strip_marks(word.lower()), set())
        if not found or word.lower() in found or (variant == "unique" and len(found) > 1):
            return word
        best = max(sorted(found), key=lambda w: zipf_frequency(w, "vi"))
        if word.isupper() and len(word) > 1:
            return best.upper()
        return best.capitalize() if word[0].isupper() else best

    return WORD.sub(fix, norm(text))


def count_changes(reference: str, before: str, after: str) -> dict[str, int]:
    """The pass never adds or removes a word, so the words before and after pair up in order."""
    old, new = words(before), words(after)
    assert len(old) == len(new)
    truth: list[str | None] = [x for x, y in align(words(reference), old) if y is not None]
    changed = [(t, o, n) for t, o, n in zip(truth, old, new, strict=True) if o != n]
    return {
        "changed": len(changed),
        "repaired": sum(n == t for t, _, n in changed),
        "invented": sum(n != t for t, _, n in changed),
        "invented_from_a_right_word": sum(o == t for t, o, _ in changed),
    }


def main() -> None:
    pages, dictionary, source, out = map(Path, sys.argv[1:5])
    groups = load(dictionary)
    listed: Callable[[str], bool] = lambda w: w in groups.get(strip_marks(w), set())  # noqa: E731
    rows = json.loads(source.read_text(encoding="utf-8"))["pages"]
    report: dict = {"status": "PROVISIONAL (owner checked 3 of 50 pages, #288)"}
    report["source"] = source.name
    report["listed_words"] = sum(map(len, groups.values()))
    texts = {r["id"]: (pages / "text" / f"{r['id']}.txt").read_text(encoding="utf-8") for r in rows}
    wrong = [
        y
        for r in rows
        for x, y in align(words(texts[r["id"]]), words(r["hyp"]))
        if x and y and x != y and strip_marks(x) == strip_marks(y)
    ]
    report["wrong_in_marks_only"] = len(wrong)
    report["of_which_a_listed_word"] = sum(map(listed, wrong))
    for variant in ("unique", "frequent"):
        scored, changes = [], defaultdict(int)
        for r in rows:
            fixed = pass_over(r["hyp"], groups, variant)
            scored.append(score_page(texts[r["id"]], fixed))
            for key, value in count_changes(texts[r["id"]], r["hyp"], fixed).items():
                changes[key] += value
        report[variant] = {**summarise(scored), **changes}
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
