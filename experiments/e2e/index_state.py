"""Keyword ranking right after an upload against the ranking after a VACUUM (#461).

Ingestion writes each chunk twice (text, then its vector), so until Postgres cleans up, the BM25
index may count the old copies too. Saves the app's keyword top 30 for the 208 blind questions.

  BOOK_ID=<uuid> uv run python experiments/e2e/index_state.py save <out.json>
  uv run python experiments/e2e/index_state.py compare <before.json> <after.json>
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from book_rag_api.retrieval import SqlChunkSearcher

URL = "postgresql+asyncpg://bookrag:bookrag@127.0.0.1:5432/bookrag"
QUESTIONS = Path(__file__).parent.parent / "book-testset" / "questions.jsonl"


async def save() -> dict[str, Any]:
    rows = [json.loads(x) for x in QUESTIONS.read_text("utf-8").splitlines() if x]
    engine = create_async_engine(URL)
    searcher = SqlChunkSearcher(async_sessionmaker(engine))
    book = UUID(os.environ["BOOK_ID"])
    ranked: dict[str, list[str]] = {}
    for r in rows:
        if r["kind"] == "blind":
            hits = await searcher.text_search([book], r["question"], 30, owner_id="dev-user")
            ranked[r["id"]] = [str(h.id) for h in hits]
    async with engine.connect() as conn:
        state = (
            await conn.execute(
                text(
                    "SELECT n_live_tup, n_dead_tup, vacuum_count, autovacuum_count,"
                    " pg_relation_size('ix_chunks_bm25') AS index_bytes"
                    " FROM pg_stat_user_tables WHERE relname = 'chunks'"
                )
            )
        ).one()
    await engine.dispose()
    print(f"{len(ranked)} questions; {dict(state._mapping)}")
    return {"state": dict(state._mapping), "ranked": ranked}


def compare(before: dict[str, Any], after: dict[str, Any]) -> None:
    a, b = before["ranked"], after["ranked"]
    assert a.keys() == b.keys()
    for k in (1, 5, 30):
        order = sum(a[q][:k] != b[q][:k] for q in a)
        members = sum(set(a[q][:k]) != set(b[q][:k]) for q in a)
        print(f"top {k}: order differs for {order} of {len(a)} questions, members for {members}")


if __name__ == "__main__":
    if sys.argv[1] == "save":
        Path(sys.argv[2]).write_text(json.dumps(asyncio.run(save())), "utf-8")
    else:
        compare(*(json.loads(Path(p).read_text("utf-8")) for p in sys.argv[2:4]))
