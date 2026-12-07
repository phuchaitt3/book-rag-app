"""Flag spans of a reader's output that may be invented text (#366). A person decides.

Usage:
    python experiments/pages/invented_text.py flag <pages_dir> <outputs> <out_json>
        [--set heldout|dev|all] [--n 5]
    python experiments/pages/invented_text.py plant <pages_dir> [--base <outputs>]

`<outputs>` is a reader's `.jsonl` (rows with `id` and `text`) or the committed Tesseract `.json`
(`pages[].hyp`). Words are compared ignoring case, punctuation and tone and vowel marks. Flagged:
(a) `n` or more consecutive output words with no match in the ground truth, in reading order;
(b) a phrase of `n` words that occurs at least twice in the output and more often than in the
ground truth. The criteria are in `docs/benchmarks/page-readers.md`, "#366".

`flag` counts how much there is to read, and reports two numbers that gate nothing: the word
insertion rate and the number of repeated 5-word phrases. `plant` adds known lines to the ground
truth (or to `--base` outputs) and counts how many are flagged, for several values of `n`.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import unicodedata
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path

N = 5
SEED = 366
PLANT_LENGTHS = (3, 4, 5, 6, 8, 12)
TRIED_N = (3, 4, 5, 6, 8)

WORD = re.compile(r"[^\W_]+")


def fold(word: str) -> str:
    """Lower case, without tone and vowel marks; đ becomes d."""
    decomposed = unicodedata.normalize("NFD", word.casefold().replace("đ", "d"))
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def words(text: str) -> list[str]:
    return WORD.findall(unicodedata.normalize("NFC", text))


def unmatched(ref: list[str], hyp: list[str], n: int) -> list[tuple[int, int]]:
    """Runs [start, end) of at least `n` output words that the alignment leaves unmatched."""
    matcher = SequenceMatcher(None, ref, hyp, autojunk=False)
    spans = []
    end = 0
    for block in matcher.get_matching_blocks():  # the last block is empty, at len(hyp)
        if block.b - end >= n:
            spans.append((end, block.b))
        end = block.b + block.size
    return spans


def repeated(ref: list[str], hyp: list[str], n: int, min_count: int = 2) -> list[tuple[int, int]]:
    """Occurrences of an `n`-word phrase beyond the number the ground truth has.

    `min_count=1` is the literal wording ("more often than"), which also flags any phrase holding
    one misread word; it is kept only to report how much that would flag.
    """
    ref_count = Counter(tuple(ref[i : i + n]) for i in range(len(ref) - n + 1))
    places: dict[tuple[str, ...], list[int]] = {}
    for i in range(len(hyp) - n + 1):
        places.setdefault(tuple(hyp[i : i + n]), []).append(i)
    starts = [
        i
        for phrase, at in places.items()
        if len(at) >= min_count and len(at) > ref_count[phrase]
        for i in at[ref_count[phrase] :]
    ]
    return merge([(i, i + n) for i in starts])


def insertions(ref: list[str], hyp: list[str]) -> int:
    """Words inserted in a minimal word-level edit of `ref` into `hyp` (as counted in WER).

    Among edits of equal cost the one with the fewest insertions is counted.
    """
    row = [(j, j) for j in range(len(hyp) + 1)]  # (cost, insertions)
    for i, word in enumerate(ref, 1):
        new = [(i, 0)]
        for j, other in enumerate(hyp, 1):
            new.append(
                min(
                    (row[j - 1][0] + (word != other), row[j - 1][1]),
                    (row[j][0] + 1, row[j][1]),  # deletion
                    (new[j - 1][0] + 1, new[j - 1][1] + 1),  # insertion
                )
            )
        row = new
    return row[-1][1]


def duplicates(seq: list[str], n: int = N) -> int:
    """Occurrences of an `n`-word phrase after its first one."""
    phrases = [tuple(seq[i : i + n]) for i in range(len(seq) - n + 1)]
    return len(phrases) - len(set(phrases))


def merge(spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    for start, end in sorted(spans):
        if out and start <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], end))
        else:
            out.append((start, end))
    return out


def flag(ref_text: str, hyp_text: str, n: int = N, min_count: int = 2) -> list[tuple[int, int]]:
    """Flagged word ranges of the output, from both rules."""
    ref = [fold(w) for w in words(ref_text)]
    hyp = [fold(w) for w in words(hyp_text)]
    return merge(unmatched(ref, hyp, n) + repeated(ref, hyp, n, min_count))


def read_outputs(path: Path) -> dict[str, str]:
    raw = path.read_text(encoding="utf-8")
    if path.suffix == ".jsonl":
        rows = [json.loads(line) for line in raw.splitlines()]
        return {r["id"]: r.get("text", "") for r in rows}
    return {r["id"]: r["hyp"] for r in json.loads(raw)["pages"]}


def read_truth(pages: Path, which: str) -> dict[str, str]:
    manifest = (pages / "manifest.jsonl").read_text(encoding="utf-8").splitlines()
    ids = [m["id"] for m in map(json.loads, manifest) if which in ("all", m["set"])]
    return {i: (pages / "text" / f"{i}.txt").read_text(encoding="utf-8") for i in ids}


def run_flag(pages: Path, outputs: Path, out: Path, which: str, n: int) -> None:
    truth = read_truth(pages, which)
    hyps = read_outputs(outputs)
    report = {}
    total_words = flagged_words = literal_words = literal_pages = 0
    ref_words = inserted = output_duplicates = truth_duplicates = 0
    for page, ref in truth.items():
        hyp_words = words(hyps[page])
        spans = flag(ref, hyps[page], n)
        literal = flag(ref, hyps[page], n, min_count=1)
        total_words += len(hyp_words)
        ref_keys = [fold(w) for w in words(ref)]
        hyp_keys = [fold(w) for w in hyp_words]
        ref_words += len(ref_keys)
        inserted += insertions(ref_keys, hyp_keys)
        output_duplicates += duplicates(hyp_keys)
        truth_duplicates += duplicates(ref_keys)
        flagged_words += sum(e - s for s, e in spans)
        literal_words += sum(e - s for s, e in literal)
        literal_pages += bool(literal)
        if spans:
            report[page] = [" ".join(hyp_words[s:e]) for s, e in spans]
    summary = {
        "n": n,
        "set": which,
        "pages": len(truth),
        "pages_flagged": len(report),
        "spans": sum(map(len, report.values())),
        "flagged_words": flagged_words,
        "output_words": total_words,
        "ground_truth_words": ref_words,
        "word_insertion_rate": round(inserted / ref_words, 4),
        "repeated_5grams": output_duplicates,
        "ground_truth_repeated_5grams": truth_duplicates,
        "literal_rule_b_pages_flagged": literal_pages,
        "literal_rule_b_flagged_words": literal_words,
    }
    out.write_text(
        json.dumps({"summary": summary, "flagged": report}, ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    print(json.dumps(summary))


def plant(base: str, line: list[str], at: int) -> str:
    parts = words(base)
    return " ".join(parts[:at] + line + parts[at:])


def run_plant(pages: Path, base: Path | None) -> None:
    """Rates of finding a planted line: found means at least half of its words are flagged."""
    truth = read_truth(pages, "all")
    bases = read_outputs(base) if base else truth
    book = {page: page.split("p")[0] for page in truth}
    print(f"planted into: {base.name if base else 'ground truth'}, pages: {len(truth)}")
    for n in TRIED_N:
        for kind in ("added", "repeated"):
            rates = []
            for length in PLANT_LENGTHS:
                rng = random.Random(f"{SEED}-{kind}-{length}")  # the same plants for every n
                found = 0
                for page, ref in truth.items():
                    if kind == "added":  # text of another book
                        donor = rng.choice([p for p in truth if book[p] != book[page]])
                    else:  # text of this page, a second time
                        donor = page
                    source = words(truth[donor])
                    start = rng.randrange(len(source) - length)
                    line = source[start : start + length]
                    at = rng.randrange(len(words(bases[page])) + 1)
                    spans = flag(ref, plant(bases[page], line, at), n)
                    hit = sum(max(0, min(e, at + length) - max(s, at)) for s, e in spans)
                    found += hit * 2 >= length
                rates.append(f"{length}w {found}/{len(truth)}")
            print(f"n={n} {kind:8} " + "  ".join(rates))


def main() -> None:
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    flagger = commands.add_parser("flag")
    for name in ("pages", "outputs", "out"):
        flagger.add_argument(name, type=Path)
    flagger.add_argument("--set", default="heldout", choices=("heldout", "dev", "all"))
    flagger.add_argument("--n", type=int, default=N)
    planter = commands.add_parser("plant")
    planter.add_argument("pages", type=Path)
    planter.add_argument("--base", type=Path)
    args = parser.parse_args()
    if args.command == "flag":
        run_flag(args.pages, args.outputs, args.out, args.set, args.n)
    else:
        run_plant(args.pages, args.base)


if __name__ == "__main__":
    main()
