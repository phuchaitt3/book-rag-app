"""The copy of the chunks' vectors in Qdrant (ADR 0020).

Postgres stays the source of truth: a point holds only a chunk's id, its vector and its book's id,
so the whole collection can be rebuilt from the `chunks` table. Qdrant knows no owners; whoever
uses a result checks the owner in Postgres.

With `keywords`, a point also holds the chunk's search words, and keyword search runs here too
(ADR 0022, Proposed). Those points go into a collection of their own: points written without words
would never get them, because the copy compares ids only.
"""

from collections.abc import Collection, Iterator, Sequence
from contextlib import contextmanager
from urllib.parse import urlsplit
from uuid import UUID

import grpc
from qdrant_client import AsyncQdrantClient, models
from qdrant_client.common.client_exceptions import ResourceExhaustedResponse

from book_rag_api.models import EMBEDDING_DIM

COLLECTION = "chunks"
KEYWORD_COLLECTION = "chunks_words"
BOOK_ID = "book_id"
# The words of a chunk as Postgres makes them (`lexical.words_of_chunk`), separated by spaces.
WORDS = "words"

# Measured in docs/benchmarks/qdrant-compare.md. `HNSW_EF` is how many candidates a search looks
# at: the test chose 128 or 256 per size, and 128 left too little room above the target recall.
# Qdrant gives a book its own links in the graph once a segment holds `FULL_SCAN_KB` of its vectors
# (500 KB is 125 vectors). A search over several smaller books goes through the graph all the same
# and misses many of their chunks, so up to `EXACT_CHUNKS` chunks are compared one by one instead:
# measured in experiments/qdrant-ships/PREREG-561.md, "Small books".
HNSW_M = 16
HNSW_EF_CONSTRUCT = 64
HNSW_EF = 256
FULL_SCAN_KB = 500
EXACT_CHUNKS = 20_000

# Ids in one request; an id takes about 40 bytes.
ID_PAGE = 5000
# Books in the first answer of `counts`. It asks again for more when there are as many.
COUNTED_BOOKS = 10_000

GRPC_PORT = 6334
# Seconds, whole numbers because the client rounds them up. A search that takes this long is an
# outage: the target is 0.3 s.
SEARCH_TIMEOUT = 5
OTHER_TIMEOUT = 30

# How soon a client finds Qdrant again. gRPC's defaults let the pause between two attempts grow to
# 2 minutes, one attempt last 20 seconds, and an address be looked up every 30 seconds (a new
# container may have a new one), so questions would go on failing after Qdrant is back.
_RECONNECT = {
    "grpc.initial_reconnect_backoff_ms": 500,
    "grpc.min_reconnect_backoff_ms": 2000,
    "grpc.max_reconnect_backoff_ms": 2000,
    "grpc.dns_min_time_between_resolutions_ms": 2000,
}

# Answers that another try may change. NOT_FOUND is a Qdrant that lost its collection, which the
# copy creates again. A request that is wrong in itself (INVALID_ARGUMENT) is not among them.
_MAY_PASS = {
    grpc.StatusCode.UNAVAILABLE,
    grpc.StatusCode.DEADLINE_EXCEEDED,
    grpc.StatusCode.NOT_FOUND,
    grpc.StatusCode.RESOURCE_EXHAUSTED,
    grpc.StatusCode.CANCELLED,
    grpc.StatusCode.ABORTED,
    grpc.StatusCode.INTERNAL,
}


class VectorIndexUnavailable(ConnectionError):
    """Qdrant is away, too slow, or does not hold what it should; trying again may help."""


@contextmanager
def _translated() -> Iterator[None]:
    try:
        yield
    except ResourceExhaustedResponse as e:
        raise VectorIndexUnavailable(f"Qdrant is overloaded: {e}") from e
    except grpc.aio.AioRpcError as e:
        if e.code() in _MAY_PASS:
            raise VectorIndexUnavailable(f"Qdrant: {e.code().name}: {e.details()}") from e
        raise


class VectorIndex:
    """Create it inside the event loop that uses it: a gRPC connection belongs to one loop."""

    def __init__(self, url: str, collection: str | None = None, *, keywords: bool = False) -> None:
        parts = urlsplit(url)
        if not parts.hostname:
            raise ValueError(f"not an address of the form http://host:{GRPC_PORT}: {url!r}")
        self.keywords = keywords
        self._collection = collection or (KEYWORD_COLLECTION if keywords else COLLECTION)
        self._client = AsyncQdrantClient(
            host=parts.hostname,
            grpc_port=parts.port or GRPC_PORT,
            https=parts.scheme == "https",
            prefer_grpc=True,
            check_compatibility=False,  # a blocking HTTP call
            timeout=OTHER_TIMEOUT,
            grpc_options=dict(_RECONNECT),
        )

    async def aclose(self) -> None:
        await self._client.close()

    async def ensure(self) -> None:
        """Create the collection and its indexes (book id; with `keywords`, words) if missing.

        Several processes may do this at once, and one may have died between the two steps.
        """
        with _translated():
            if not await self._client.collection_exists(self._collection):
                try:
                    await self._client.create_collection(
                        self._collection,
                        vectors_config=models.VectorParams(
                            size=EMBEDDING_DIM, distance=models.Distance.COSINE
                        ),
                        hnsw_config=models.HnswConfigDiff(
                            m=HNSW_M,
                            ef_construct=HNSW_EF_CONSTRUCT,
                            full_scan_threshold=FULL_SCAN_KB,
                        ),
                    )
                except grpc.aio.AioRpcError:
                    # Fine if another process was faster.
                    if not await self._client.collection_exists(self._collection):
                        raise
            info = await self._client.get_collection(self._collection)
            if BOOK_ID not in info.payload_schema:
                # `is_tenant` keeps the vectors of one book together on disk, so a search touches
                # only its books' points.
                await self._client.create_payload_index(
                    self._collection,
                    BOOK_ID,
                    field_schema=models.KeywordIndexParams(
                        type=models.KeywordIndexType.KEYWORD, is_tenant=True
                    ),
                    wait=True,
                )
            if self.keywords and WORDS not in info.payload_schema:
                # The words arrive ready made: split at spaces and nowhere else, keep the case.
                # Ranking is BM25 with Qdrant's defaults, k = 1.2 and b = 0.75.
                await self._client.create_payload_index(
                    self._collection,
                    WORDS,
                    field_schema=models.TextIndexParams(
                        type=models.TextIndexType.TEXT,
                        tokenizer=models.TokenizerType.WHITESPACE,
                        lowercase=False,
                        scoring=models.TextScoringParams(type=models.TextScoringType.BM25),
                    ),
                    wait=True,
                )

    async def upsert(
        self,
        book_id: UUID,
        ids: Sequence[UUID],
        vectors: Sequence[Sequence[float]],
        words: Sequence[str] | None = None,
    ) -> None:
        """Add chunks of one book, or write them again. When it returns, a search finds them."""
        if (words is None) == self.keywords:
            raise ValueError(
                "words go with the points of a collection with keywords, and only there"
            )
        payloads: list[dict[str, str]] = [{BOOK_ID: str(book_id)} for _ in ids]
        if words is not None:
            for payload, text in zip(payloads, words, strict=True):
                payload[WORDS] = text
        with _translated():
            await self._client.upsert(
                self._collection,
                points=models.Batch(
                    ids=[str(i) for i in ids],
                    vectors=[list(v) for v in vectors],
                    payloads=list(payloads),
                ),
                wait=True,
            )

    async def delete_book(self, book_id: UUID) -> None:
        with _translated():
            await self._client.delete(
                self._collection,
                points_selector=models.FilterSelector(filter=_of_books([book_id])),
                wait=True,
            )

    async def remove(self, ids: Collection[UUID]) -> None:
        """Delete these points; ids that are not there are ignored."""
        points = [str(i) for i in ids]
        with _translated():
            for start in range(0, len(points), ID_PAGE):
                await self._client.delete(
                    self._collection,
                    points_selector=models.PointIdsList(points=points[start : start + ID_PAGE]),
                    wait=True,
                )

    async def ids(self, book_id: UUID) -> set[UUID]:
        """The chunks of this book that Qdrant holds."""
        found: set[UUID] = set()
        offset = None
        with _translated():
            while True:
                points, offset = await self._client.scroll(
                    self._collection,
                    scroll_filter=_of_books([book_id]),
                    limit=ID_PAGE,
                    offset=offset,
                    with_payload=False,
                    with_vectors=False,
                )
                found.update(UUID(str(p.id)) for p in points)
                if offset is None:
                    return found

    async def count(self, book_id: UUID) -> int:
        with _translated():
            answer = await self._client.count(
                self._collection, count_filter=_of_books([book_id]), exact=True
            )
        return answer.count

    async def counts(self) -> dict[UUID, int]:
        """How many points each book has. Books without any are left out."""
        limit = COUNTED_BOOKS
        with _translated():
            while True:
                answer = await self._client.facet(
                    self._collection, BOOK_ID, limit=limit, exact=True
                )
                if len(answer.hits) < limit:
                    # A book whose points were deleted may stay in the list for a while, with 0.
                    return {UUID(str(h.value)): h.count for h in answer.hits if h.count}
                limit *= 10

    async def search(
        self, book_ids: Sequence[UUID], embedding: Sequence[float], limit: int
    ) -> list[UUID]:
        """Ids of the nearest chunks of these books, best first, whoever owns them."""
        books = _of_books(book_ids)
        with _translated():
            # An estimate from the index on the book id. Up to 17% too low for many books, which
            # sends a few searches more to the exact comparison.
            size = await self._client.count(
                self._collection, count_filter=books, exact=False, timeout=SEARCH_TIMEOUT
            )
            answer = await self._client.query_points(
                self._collection,
                query=list(embedding),
                query_filter=books,
                search_params=models.SearchParams(
                    hnsw_ef=HNSW_EF, exact=size.count <= EXACT_CHUNKS
                ),
                limit=limit,
                with_payload=False,
                timeout=SEARCH_TIMEOUT,
            )
        return [UUID(str(p.id)) for p in answer.points]

    async def keyword_search(self, book_ids: Sequence[UUID], words: str, limit: int) -> list[UUID]:
        """Ids of the chunks of these books that hold a word of `words`, best BM25 score first,
        whoever owns them. The word statistics are those of the whole collection (#422)."""
        with _translated():
            answer = await self._client.query_points(
                self._collection,
                query=models.TextQuery(text=words),
                using=WORDS,
                query_filter=_of_books(book_ids),
                limit=limit,
                with_payload=False,
                timeout=SEARCH_TIMEOUT,
            )
        return [UUID(str(p.id)) for p in answer.points]


def _of_books(book_ids: Sequence[UUID]) -> models.Filter:
    return models.Filter(
        must=[
            models.FieldCondition(
                key=BOOK_ID, match=models.MatchAny(any=[str(b) for b in book_ids])
            )
        ]
    )
