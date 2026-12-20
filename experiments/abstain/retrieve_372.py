"""Save what the app retrieved for the #291 set U questions that did not abstain (#372).

Set U is the 136 questions with ids u3-*.

Retrieval only: POST /books/{id}/chat, read the first SSE event (`citations`), close the stream,
so no answer is generated. The API must run with the abstain thresholds off, or an abstaining
reply has no citations. Passage text is read from the database afterwards (the citation event
carries ids and scores, not text).

Selection, fixed before any passage was read: the questions of set U whose top reranker score in
the #291 reranker-on run was at least 0.2557 (the old cut-off; they did not abstain), plus a
random 20 of the others, drawn with random.Random(372) from the sorted ids.

  BOOK_ID=<uuid> PSQL="docker compose -p real285 -f ... exec -T db psql -U bookrag -tAc" \
    uv run python experiments/abstain/retrieve_372.py
"""

from __future__ import annotations

import json
import os
import random
import shlex
import subprocess
import urllib.request
from pathlib import Path

HERE = Path(__file__).parent
ROOT = HERE.parent
API_URL = os.environ.get("API_URL", "http://localhost:8000")
BOOK_ID = os.environ["BOOK_ID"]
PSQL = shlex.split(os.environ["PSQL"])
OUT = Path(os.environ.get("OUT", HERE / "retrieved-291.json"))
OLD_CUT = 0.2557
SEED = 372
N_ABSTAINED = 20
TOP_K = 5
SCORES = ROOT / "e2e" / "results" / "abstain-scores-291-rerank.json"


def citations(question: str) -> list[dict[str, object]]:
    body = json.dumps({"question": question, "top_k": TOP_K}).encode()
    request = urllib.request.Request(
        f"{API_URL}/books/{BOOK_ID}/chat",
        data=body,
        headers={"Content-Type": "application/json", "X-Dev-User": "dev-user"},
    )
    event = data = None
    with urllib.request.urlopen(request, timeout=120) as response:
        for raw in response:
            line = raw.decode().rstrip("\n")
            if line.startswith("event:"):
                event = line[6:].strip()
            elif line.startswith("data:"):
                data = line[5:].strip()
            elif not line and event == "citations":
                break
    return json.loads(data or "[]")


def chunk_texts(ids: list[str]) -> dict[str, str]:
    listed = ",".join(f"'{i}'" for i in ids)
    sql = (
        "select json_agg(json_build_object('id', id, 'text', text)) "
        f"from chunks where id in ({listed})"
    )
    out = subprocess.run([*PSQL, sql], capture_output=True, text=True, check=True).stdout
    return {r["id"]: r["text"] for r in json.loads(out)}


def main() -> None:
    scored = json.loads(SCORES.read_text(encoding="utf-8"))["results"]
    unanswerable = {
        r["id"]: r for r in scored if not r["answerable"] and r["kind"] == "unanswerable"
    }
    questions = {}
    for path in (HERE / "questions.abstain.jsonl",):
        for line in path.read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            questions[row["id"]] = row
    through = sorted(i for i, r in unanswerable.items() if (r["top_score"] or 0) >= OLD_CUT)
    abstained = sorted(i for i in unanswerable if i not in through)
    picked = sorted(random.Random(SEED).sample(abstained, N_ABSTAINED))
    print(f"unanswerable {len(unanswerable)}: passed {len(through)}, abstained {len(abstained)}")
    rows = []
    for group, ids in (("passed", through), ("abstained-sample", picked)):
        for qid in ids:
            q = questions[qid]
            cites = citations(str(q["question"]))
            rows.append(
                {
                    "id": qid,
                    "group": group,
                    "category": q.get("category"),
                    "question": q["question"],
                    "old_top_score": unanswerable[qid]["top_score"],
                    "retrieved": [
                        {
                            "chunk_id": c["chunk_id"],
                            "score": c["score"],
                            "page": c.get("page"),
                            "section": c.get("section"),
                        }
                        for c in cites
                    ],
                }
            )
    texts = chunk_texts(sorted({c["chunk_id"] for r in rows for c in r["retrieved"]}))
    for r in rows:
        for c in r["retrieved"]:
            c["text"] = texts[c["chunk_id"]]
    OUT.write_text(
        json.dumps({"book_id": BOOK_ID, "seed": SEED, "rows": rows}, ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    print(f"{len(rows)} questions -> {OUT}")


if __name__ == "__main__":
    main()
