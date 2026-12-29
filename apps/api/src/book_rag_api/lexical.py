"""The words of keyword search, which runs in Qdrant (ADR 0023).

A chunk and a question go through the same rules, in SQL functions (migrations 0009 and 0012): the
lexemes of the `simple` text search configuration, plus each pair of neighbouring words joined by
`qxq` (#95: a stand-in for word segmentation that needs no dependency). `simple` has no stemming
and no stop words, so it works for Vietnamese.
"""

from typing import Any

from sqlalchemy import ColumnElement, func, text

from book_rag_api.models import Chunk


def words_of_chunk() -> ColumnElement[Any]:
    """A column of `chunks`: its search words separated by spaces, made from the text."""
    return func.bm25_chunk_words(Chunk.text)


# The words of a question, separated by spaces; NULL when it has none.
QUERY_WORDS = text("SELECT bm25_words(:query)")
