"""The app's search with the Postgres settings under test (#521)."""

from __future__ import annotations

from app_search import LightSearcher


class Tuned(LightSearcher):
    """The app's search with extra `SET LOCAL` statements after its own."""

    def __init__(self, sessions, tune: list[str]) -> None:
        super().__init__(sessions)
        self.tune = tune

    async def _fetch(self, stmt, setup=()):
        return await super()._fetch(stmt, [*setup, *self.tune])


class CandidateSearcher(LightSearcher):
    """`tune` on every vector search, and `force` as well when a chat covers several books.

    The keyword search keeps the app's own settings: forcing the vector index would slow it.
    """

    def __init__(self, sessions, tune: list[str], force: list[str]) -> None:
        super().__init__(sessions)
        self.one_book, self.many_books = Tuned(sessions, tune), Tuned(sessions, [*tune, *force])

    async def vector_search(self, book_ids, embedding, limit, *, owner_id):
        searcher = self.many_books if len(book_ids) > 1 else self.one_book
        return await searcher.vector_search(book_ids, embedding, limit, owner_id=owner_id)
