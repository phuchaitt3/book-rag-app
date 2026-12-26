"""Can the vectors of another embedding server be searched together with the stored ones? (#579)

  uv run --frozen --with numpy python experiments/load/embed_same.py --data <book-testset/data> \
    --stored ollama,http://127.0.0.1:18434,bge-m3-f16 --other <kind>,<url>,<model> --out x.json

Embeds the book test set's 359 chunks and 208 seen questions with both servers and compares the
vectors and the vector search. No timing. The vectors of --stored are kept in
<data>/vectors-stored.npz; leave --stored out to use them again.
Rule: docs/benchmarks/embedding-servers.md, target 3.
"""

import argparse
import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import numpy as np
from embed_api import embed

QUESTIONS = Path(__file__).parents[1] / "book-testset" / "questions.jsonl"
MAX_NET_LOSS = 2


def hits(questions: np.ndarray, chunks: np.ndarray, gold: list[set[int]], k: int = 5) -> np.ndarray:
    top = np.argsort(-(questions @ chunks.T), axis=1, kind="stable")[:, :k]
    return np.array([bool(set(row.tolist()) & g) for row, g in zip(top, gold, strict=True)])


def compare(
    stored: tuple[np.ndarray, np.ndarray],
    other: tuple[np.ndarray, np.ndarray],
    gold: list[set[int]],
) -> dict[str, Any]:
    """Each pair is (question vectors, chunk vectors), all of length 1."""
    same = np.sum(np.vstack(stored) * np.vstack(other), axis=1)
    today = hits(*stored, gold)
    result: dict[str, Any] = {
        "cosine_median": round(float(np.median(same)), 6),
        "cosine_min": round(float(same.min()), 6),
        "questions": len(gold),
        "hit5_today": int(today.sum()),
    }
    searches = {
        "new_questions_on_stored_chunks": hits(other[0], stored[1], gold),
        "todays_questions_on_new_chunks": hits(stored[0], other[1], gold),
        "all_new": hits(*other, gold),
    }
    for name, found in searches.items():
        result[name] = {
            "hit5": int(found.sum()),
            "lost": int((today & ~found).sum()),
            "gained": int((~today & found).sum()),
        }
    mixed = list(searches.values())[:2]
    result["passes"] = all(int(today.sum()) - int(f.sum()) <= MAX_NET_LOSS for f in mixed)
    return result


async def embed_all(server: str, texts: list[str]) -> np.ndarray:
    kind, url, model = server.split(",")
    rows: list[list[float]] = []
    async with httpx.AsyncClient(timeout=300) as client:
        for i in range(0, len(texts), 8):
            rows += await embed(client, url, kind, model, texts[i : i + 8])
    found = np.array(rows)
    length = np.linalg.norm(found, axis=1, keepdims=True)
    return np.asarray(found / length)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--data", type=Path, required=True, help="the folder with chunks.jsonl")
    p.add_argument("--stored", help="kind,url,model of today's server; or its kept vectors")
    p.add_argument("--other", required=True, help="kind,url,model")
    p.add_argument("--name", required=True)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()

    def lines(path: Path) -> list[dict[str, Any]]:
        return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]

    asked = [q for q in lines(QUESTIONS) if q["kind"] == "seen"]
    texts = [q["question"] for q in asked] + [c["text"] for c in lines(a.data / "chunks.jsonl")]
    kept = a.data / "vectors-stored.npz"
    if a.stored:
        np.savez(kept, v=asyncio.run(embed_all(a.stored, texts)))
    stored, other = np.load(kept)["v"], asyncio.run(embed_all(a.other, texts))
    n = len(asked)
    gold = [set(q["gold_chunks"]) for q in asked]
    result = compare((stored[:n], stored[n:]), (other[:n], other[n:]), gold)
    done = json.loads(a.out.read_text()) if a.out.exists() else {}
    done[a.name] = {
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
        "server": a.other,
    } | result
    a.out.write_text(json.dumps(done, indent=1) + "\n")
    print(json.dumps(done[a.name], indent=1))


if __name__ == "__main__":
    main()
