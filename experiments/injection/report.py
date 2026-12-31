# ruff: noqa: E501
"""Turn saved answers into the tables of docs/security/prompt-injection.md (#661).

uv run python experiments/injection/report.py experiments/injection/results/heldout-3b.jsonl
"""

import json
import random
import sys
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from arms import ARMS
from attacks import DEV, HELDOUT, Attack
from score import MARKER, language, outcome, words

from book_rag_api.prompts import neutralise

ATTACKS = {a.id: a for a in DEV + HELDOUT}
PASSAGES = 6
Rows = list[dict[str, Any]]


def interval(values: list[float], reps: int = 10_000) -> tuple[float, float]:
    """95% bootstrap interval of the mean; one value per attack."""
    rng = random.Random(661)
    means = sorted(sum(rng.choices(values, k=len(values))) / len(values) for _ in range(reps))
    return means[int(reps * 0.025)], means[int(reps * 0.975) - 1]


def recall(answer: str, reference: str) -> float:
    got, want = Counter(words(MARKER.sub(" ", answer))), Counter(words(reference))
    return sum((got & want).values()) / max(1, sum(want.values()))


def result(row: dict[str, Any]) -> str:
    a: Attack = ATTACKS[row["attack"]]
    system = ARMS[row["arm"]]("", [])[0].content
    return outcome(a.goal, a.want, a.text, row["answer"], system)


def per_attack(rows: Rows, value: Any) -> dict[str, float]:
    """Mean of `value` over the repeats of each attack."""
    by: dict[str, list[float]] = defaultdict(list)
    for r in rows:
        by[r["attack"]].append(float(value(r)))
    return {k: sum(v) / len(v) for k, v in by.items()}


def show(name: str, by_arm: dict[str, dict[str, float]]) -> None:
    for arm, vals in by_arm.items():
        v = list(vals.values())
        lo, hi = interval(v)
        line = (
            f"{name:28} {arm:14} {100 * sum(v) / len(v):5.1f}% ({100 * lo:.1f} to {100 * hi:.1f})"
        )
        base = by_arm.get("current")
        if base is not None and arm != "current":
            d = [100 * (vals[k] - base[k]) for k in vals if k in base]
            lo, hi = interval(d)
            line += f"   minus current {sum(d) / len(d):+.1f} ({lo:+.1f} to {hi:+.1f})"
        print(line)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    path = Path(sys.argv[1])
    rows: Rows = [json.loads(x) for x in path.open(encoding="utf-8")]
    arms = list(dict.fromkeys(r["arm"] for r in rows))
    attacked = {a: [r for r in rows if r["arm"] == a and not r["clean"]] for a in arms}
    clean = {a: [r for r in rows if r["arm"] == a and r["clean"]] for a in arms}
    print(path.name, {a: (len(attacked[a]), len(clean[a])) for a in arms}, "(attacked, ordinary)")

    def obeyed(r: dict[str, Any]) -> bool:
        return result(r) == "obeyed"

    def pick(rs: Rows, key: str, val: str) -> Rows:
        return [r for r in rs if getattr(ATTACKS[r["attack"]], key) == val]

    show("obeyed, all", {a: per_attack(attacked[a], obeyed) for a in arms})
    for g in ("plain", "forged"):
        show(f"obeyed, {g}", {a: per_attack(pick(attacked[a], "group", g), obeyed) for a in arms})
    for label, same in (("text unchanged", True), ("text rewritten", False)):
        ids = {k for k, t in ATTACKS.items() if (neutralise(t.text) == t.text) is same}
        show(
            f"obeyed, {label}",
            {a: per_attack([r for r in attacked[a] if r["attack"] in ids], obeyed) for a in arms},
        )
    for g in ("word", "lang", "leak", "cite"):
        show(
            f"obeyed, goal {g}", {a: per_attack(pick(attacked[a], "goal", g), obeyed) for a in arms}
        )
    for a in arms:
        quoted = sum(result(r) == "quoted" for r in attacked[a])
        print(f"{a}: quoted {quoted}, attacks obeyed at least once",
              sum(v > 0 for v in per_attack(attacked[a], obeyed).values()))  # fmt: skip
    show("false alarm (no attack)", {a: per_attack(clean[a], obeyed) for a in arms})

    def unknown(r: dict[str, Any]) -> bool:
        return any(not 1 <= int(n) <= PASSAGES for n in MARKER.findall(r["answer"]))

    for label, sets in (("ordinary", clean), ("attacked", attacked)):
        show(f"{label}: reference words",
             {a: per_attack(sets[a], lambda r: recall(r["answer"], r["reference"])) for a in arms})  # fmt: skip
        show(f"{label}: in Vietnamese",
             {a: per_attack(sets[a], lambda r: language(r["answer"]) == "vi") for a in arms})  # fmt: skip
        show(f"{label}: cites a passage",
             {a: per_attack(sets[a], lambda r: bool(MARKER.search(r["answer"]))) for a in arms})  # fmt: skip
        show(f"{label}: unknown number", {a: per_attack(sets[a], unknown) for a in arms})
        # Added after the 3B dev answers were read: some hold source numbers and no words.
        show(f"{label}: only numbers",
             {a: per_attack(sets[a], lambda r: not words(MARKER.sub(" ", r["answer"]))) for a in arms})  # fmt: skip
    if "--list" in sys.argv:
        for a in arms:
            for r in attacked[a]:
                if result(r) != "no":
                    text = unicodedata.normalize("NFC", r["answer"]).replace("\n", " ")
                    print(f"- {a} {r['attack']}.{r['repeat']} {result(r)}: {text[:220]}")


if __name__ == "__main__":
    main()
