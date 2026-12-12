"""Build the labelled pool for the abstain cut-off re-evaluation (#375), with its dev/test split.

Pool (344 rows), from saved scores only, no model or app run:
- answerable: the 208 reworded ("blind") questions, label `answerable`, one per source passage;
  their original wording (`c<N>-seen`) is carried along as `original_top_score`, for the easier
  check, and is not a pool row;
- unanswerable: the 136 set-U questions (ids `u3-*`, 7 patterns), label `unanswerable`.
Left out: the 19 old unanswerable, the 21 seen unanswerable and the 40 partly answered.

Split (one headline seed, SEED, fixed here before any test number was computed):
- answerable: by `source_chunk`, 50/50, so an original and its reworded copy share a side;
- unanswerable: by pattern (`category`), 50/50 within each pattern.
An odd group gives its extra item to dev. `split_pool(rows, seed)` is reused with other seeds
by the analysis script for the spread.

  uv run python experiments/abstain/build_pool.py
"""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

HERE = Path(__file__).parent
SCORES = HERE.parent / "e2e" / "results" / "abstain-scores-291-rerank.json"
TESTSET = HERE.parent / "book-testset" / "questions.jsonl"
UNANSWERABLE = HERE / "questions.abstain.jsonl"
POOL = HERE / "questions.pool.jsonl"
SEED = 375  # headline seed, written before any test number was computed
EXPECTED = {"answerable": 208, "unanswerable": 136}


def load_pool() -> list[dict[str, Any]]:
    scores = {str(r["id"]): r for r in json.loads(SCORES.read_text("utf-8"))["results"]}
    questions = {}
    for path in (TESTSET, UNANSWERABLE):
        for line in path.read_text("utf-8").splitlines():
            if line.strip():
                q = json.loads(line)
                questions[str(q["id"])] = q
    rows: list[dict[str, Any]] = []
    for ident, r in scores.items():
        if r["kind"] == "blind" and r["answerable"]:
            q = questions[ident]
            seen = scores[ident.removesuffix("-blind") + "-seen"]
            rows.append(
                {
                    "id": ident,
                    "label": "answerable",
                    "type": "blind-paraphrase",
                    "source_chunk": q["source_chunk"],
                    "question": q["question"],
                    "top_score": r["top_score"],
                    "original_id": seen["id"],
                    "original_top_score": seen["top_score"],
                }
            )
        elif r["kind"] == "unanswerable" and ident.startswith("u3-"):
            rows.append(
                {
                    "id": ident,
                    "label": "unanswerable",
                    "type": r["category"],
                    "source_chunk": None,
                    "question": questions[ident]["question"],
                    "top_score": r["top_score"],
                }
            )
    counts = {k: sum(r["label"] == k for r in rows) for k in EXPECTED}
    if counts != EXPECTED:
        raise SystemExit(f"pool has {counts}, expected {EXPECTED}")
    if any(r["top_score"] is None for r in rows):
        raise SystemExit("a pool row has no score")
    return sorted(rows, key=lambda r: str(r["id"]))


def _halves(items: list[Any], rng: random.Random) -> set[Any]:
    """The dev half of `items`: a shuffle of the sorted items, the larger half first."""
    ordered = sorted(items)
    rng.shuffle(ordered)
    return set(ordered[: (len(ordered) + 1) // 2])


def split_pool(rows: list[dict[str, Any]], seed: int) -> dict[str, str]:
    """Map row id to "dev" or "test" for one seed."""
    rng = random.Random(seed)
    chunks = sorted({r["source_chunk"] for r in rows if r["label"] == "answerable"})
    dev_chunks = _halves(chunks, rng)
    part: dict[str, str] = {}
    for r in rows:
        if r["label"] == "answerable":
            part[r["id"]] = "dev" if r["source_chunk"] in dev_chunks else "test"
    for pattern in sorted({r["type"] for r in rows if r["label"] == "unanswerable"}):
        ids = [r["id"] for r in rows if r["label"] == "unanswerable" and r["type"] == pattern]
        dev_ids = _halves(ids, rng)
        for ident in ids:
            part[ident] = "dev" if ident in dev_ids else "test"
    return part


def main() -> None:
    rows = load_pool()
    part = split_pool(rows, SEED)
    with POOL.open("w", encoding="utf-8", newline="\n") as fh:
        for r in rows:
            fh.write(json.dumps({**r, "part": part[r["id"]]}, ensure_ascii=False) + "\n")
    for p in ("dev", "test"):
        a = sum(part[r["id"]] == p and r["label"] == "answerable" for r in rows)
        u = sum(part[r["id"]] == p and r["label"] == "unanswerable" for r in rows)
        print(f"{p}: {a} answerable, {u} unanswerable")


if __name__ == "__main__":
    main()
