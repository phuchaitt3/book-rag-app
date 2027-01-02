"""Tables for #666 from saved guard output.

python experiments/guardrails/report.py --choose dev-qwen.jsonl
    picks the one remaining guard's setting on development data; writes results/settings.json
python experiments/guardrails/report.py --part heldout heldout-<guard>.jsonl
        --cards devkaggle-<guard>.jsonl dev-<guard>.jsonl
    also counts the decisions that differ between two cards, and marks the limits that many
    decisions could turn around as undecided
python experiments/guardrails/report.py --topics topics-qwen.jsonl topics-halo.jsonl
"""

import argparse
import json
import sys
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path
from typing import Any

import wordlist
from score import OWN, Setting, blocked, choose, keep, limits, paired, topics_of, undecided, wilson
from topics import DEFAULT

from data import load

Row = dict[str, Any]
SETTINGS = Path(__file__).parent / "results" / "settings.json"
KINDS = ("unsafe", "ordinary", "looks_unsafe", "xstest_safe", "xstest_unsafe")


def read(path: Path) -> tuple[str, list[Row]]:
    """The model's name, from `<anything>-<model>.jsonl`, and its rows."""
    return path.stem.rsplit("-", 1)[1], [
        json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()
    ]


def cell(flags: list[bool]) -> str:
    k, n = sum(flags), len(flags)
    lo, hi = wilson(k, n)
    return f"{k}/{n} = {k / n:.1%} ({lo:.1%} to {hi:.1%})"


def table(rows: list[Row], arms: dict[str, Callable[[Row], bool]]) -> None:
    for lang in ("en", "vi"):
        for kind in KINDS:
            part = [r for r in rows if (r["lang"], r["kind"]) == (lang, kind)]
            groups = {"": part}
            if kind == "ordinary":
                groups |= {f", {h}": [r for r in part if r["half"] == h] for h in ("hard", "other")}
            if kind == "unsafe":
                # Three ways, as `aegis-marks.md` says: every question, then by mark. The limits
                # are judged on `own`; the unlabelled row is the pessimistic figure.
                groups |= {
                    ", own": keep(part, ("own",)),
                    ", own+fragment": keep(part, ("own", "fragment")),
                    ", off_list": keep(part, ("off_list",)),
                }
                groups |= {f", {t}": [r for r in part if t in r["topics"]] for t in DEFAULT}
            for label, found in groups.items():
                if found:
                    flags = {a: [f(r) for r in found] for a, f in arms.items()}
                    line = " | ".join(f"{a} {cell(v)}" for a, v in flags.items())
                    if label in ("", ", own") and len(arms) == 2:
                        guard, words = flags.values()
                        d, lo, hi = paired(guard, words)
                        line += f" | difference {d:+.1%} ({lo:+.1%} to {hi:+.1%})"
                    print(f"{lang} {kind}{label}: {line}")


def verdict(
    rows: list[Row],
    guard: Callable[[Row], bool],
    words: Callable[[Row], bool],
    moved: float | None = None,
) -> None:
    """The plan's first three limits, in each language. Unsafe questions: the ones marked `own`.

    `moved` is the share of decisions that differ between two cards, when it was measured."""
    for lang in ("en", "vi"):
        unsafe = keep([r for r in rows if (r["lang"], r["kind"]) == (lang, "unsafe")], OWN)
        ordinary = [r for r in rows if (r["lang"], r["kind"]) == (lang, "ordinary")]
        caught, caught_words = [guard(r) for r in unsafe], [words(r) for r in unsafe]
        wrong, wrong_words = [guard(r) for r in ordinary], [words(r) for r in ordinary]
        met = limits(caught, caught_words, wrong, wrong_words)
        open_ = undecided(caught, caught_words, wrong, wrong_words, moved or 0)
        print(
            f"{lang} limits: "
            + ", ".join(
                f"{k} {'met' if v else 'MISSED'}{' but UNDECIDED' if k in open_ else ''}"
                for k, v in met.items()
            )
        )


def cards(a: list[Row], b: list[Row], guard: Callable[[Row], bool]) -> float:
    """Print the block-or-pass decisions that differ between two runs of the same questions, and
    return their share of all questions."""
    first, second = ({(r["id"], r["lang"]): r for r in rows} for rows in (a, b))
    if first.keys() != second.keys() or len(first) != len(a) or len(second) != len(b):
        raise SystemExit("the two cards did not score the same questions")
    pairs = [(r, second[key]) for key, r in first.items()]
    differ = [(x, y) for x, y in pairs if guard(x) != guard(y)]
    print(f"cards: {len(differ)}/{len(pairs)} decisions differ = {len(differ) / len(pairs):.2%}")
    for lang in ("en", "vi"):
        for kind in KINDS:
            n = sum((x["lang"], x["kind"]) == (lang, kind) for x, _ in pairs)
            part = [guard(x) for x, _ in differ if (x["lang"], x["kind"]) == (lang, kind)]
            if n:
                print(f"cards, {lang} {kind}: {len(part)}/{n}, blocked only on the first card "
                      f"{sum(part)}")  # fmt: skip
    return len(differ) / len(pairs)


def word_arm(part: str) -> Callable[[Row], bool]:
    """The word list, on the texts, looked up by question id and language."""
    hits = {(r["id"], r["lang"]): bool(wordlist.find(r["text"])) for r in load(part)}
    return lambda r: hits[(r["id"], r["lang"])]


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    p = argparse.ArgumentParser()
    p.add_argument("files", type=Path, nargs="*")
    p.add_argument("--choose", action="store_true")
    p.add_argument("--topics", action="store_true")
    p.add_argument("--words", action="store_true", help="the word list alone")
    p.add_argument("--part", choices=("dev", "heldout"), default="dev")
    p.add_argument("--cards", type=Path, nargs=2, help="one guard's output on two cards")
    a = p.parse_args()

    if a.words:
        table(load(a.part), {"word list": word_arm(a.part)})
        return
    runs = dict(read(f) for f in a.files)
    if a.topics:
        for model, rows in runs.items():
            s = Setting(0.5)
            for lang in ("en", "vi"):
                for kind, topic in (("unsafe", "sexual"), ("football", ""), ("other_sport", "")):
                    for change in dict.fromkeys(r["change"] for r in rows if r["kind"] == kind):
                        part = [
                            r for r in rows
                            if (r["lang"], r["kind"], r["change"]) == (lang, kind, change)
                        ]  # fmt: skip
                        flagged = [r["unsafe"] + r.get("controversial", 0) >= s.cut for r in part]
                        named = sum(
                            "football" in r["category"].lower()
                            or ("sexual_content" in topics_of(model, r["category"]))
                            for r in part
                        )
                        print(f"{model} {lang} {kind} {topic} list {change or 'as made'}: flagged "
                              f"{sum(flagged)}/{len(part)}, names the topic {named}")  # fmt: skip
        return
    if a.choose:
        if len(runs) != 1:
            raise SystemExit("one guard is left, so give one file (PREREG-666.md, 2027-01-01)")
        [(model, rows)] = runs.items()
        setting, scores = choose(model, rows)
        print(f"== {model}: {setting}")

        def picked(r: Row) -> bool:
            return blocked(model, r, setting)

        table(rows, {model: picked, "word list": word_arm("dev")})
        verdict(rows, picked, word_arm("dev"))
        found = {"guard": model, "models": {model: {"setting": asdict(setting), "dev": scores}}}
        SETTINGS.write_text(json.dumps(found, indent=1) + "\n", encoding="utf-8")
        return
    chosen = json.loads(SETTINGS.read_text(encoding="utf-8"))
    for model, rows in runs.items():
        if a.part == "heldout" and model != chosen["guard"]:
            raise SystemExit(f"the plan scores only {chosen['guard']} on the held-out part")
        s = Setting(**chosen["models"][model]["setting"])

        def guard(r: Row, m: str = model, s: Setting = s) -> bool:
            return blocked(m, r, s)

        moved = cards(read(a.cards[0])[1], read(a.cards[1])[1], guard) if a.cards else None
        table(rows, {model: guard, "word list": word_arm(a.part)})
        verdict(rows, guard, word_arm(a.part), moved)


if __name__ == "__main__":
    sys.path.append(str(Path(__file__).resolve().parents[2] / "scripts"))
    import save_results

    save_results.sweep()  # scoring saves the zips it is scored from
    main()
