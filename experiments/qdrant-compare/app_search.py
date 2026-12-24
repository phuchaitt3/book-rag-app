"""The app's own search without the vector that it loads and never reads (#491)."""

from __future__ import annotations

from sqlalchemy.orm import defer

from book_rag_api.models import Chunk
from book_rag_api.retrieval import SqlChunkSearcher


class LightSearcher(SqlChunkSearcher):
    """`SqlChunkSearcher`, but the rows come back without `Chunk.embedding`."""

    async def _fetch(self, stmt, setup=()):
        return await super()._fetch(stmt.options(defer(Chunk.embedding)), setup)
