"""Write the 30-pair meaning-drift check for the owner (#375).

The reworded (blind) answerable questions were written without the passage in view, a second
generation step. This draws 30 of the test-part pairs (original question, reworded question,
evidence sentence, source passage) with random.Random(375) so a person can mark each pair
same / drifted / unsure. The file shows no score and no part label.

  CHUNKS=<path to chunks.jsonl> uv run python experiments/abstain/make_pair_check.py
"""

from __future__ import annotations

import json
import os
import random
from pathlib import Path

HERE = Path(__file__).parent
CHUNKS = Path(os.environ.get("CHUNKS", HERE.parent / "book-testset" / "data" / "chunks.jsonl"))
TESTSET = HERE.parent / "book-testset" / "questions.jsonl"
OUT = HERE / "pair-check-375.md"
N = 30


def main() -> None:
    pool = [json.loads(x) for x in (HERE / "questions.pool.jsonl").read_text("utf-8").splitlines()]
    test = sorted(r["id"] for r in pool if r["label"] == "answerable" and r["part"] == "test")
    picked = random.Random(375).sample(test, N)
    chunks = [json.loads(x) for x in CHUNKS.read_text("utf-8").splitlines() if x.strip()]
    q = {}
    for line in TESTSET.read_text("utf-8").splitlines():
        row = json.loads(line)
        q[row["id"]] = row
    lines = [
        "# Meaning-drift check for #375 (about 10 minutes)",
        "",
        "30 pairs about *Việt Nam sử lược, Quyển I*. For each, compare the **original**",
        "question (written with the passage in view) with the **reworded** one (written",
        "without it). Mark one: `same` = both ask for the same fact; `drifted` = the reworded",
        "one asks for something else, or the passage no longer answers it; `unsure`. Write",
        "the mark after the pair number, with a few words for drifted or unsure. If more than",
        "3 of 30 are drifted, those pairs are reported and dropped and the numbers recomputed.",
        "",
    ]
    for i, ident in enumerate(picked, 1):
        blind = q[ident]
        seen = q[ident.removesuffix("-blind") + "-seen"]
        passage = chunks[blind["source_chunk"]]["text"]
        note = (
            "" if blind["evidence"] in passage else " (evidence sentence not verbatim in passage)"
        )
        lines += [
            f"{i}. mark: ____  (`{ident}`, chunk {blind['source_chunk']})",
            f"   - Original: {seen['question']}",
            f"   - Reworded: {blind['question']}",
            f"   - Evidence sentence{note}: {blind['evidence']}",
            f"   - Passage: {passage}",
            "",
        ]
    OUT.write_text("\n".join(lines), encoding="utf-8", newline="\n")
    print(f"wrote {N} pairs to {OUT.name}")


if __name__ == "__main__":
    main()
