# 0023: Keyword search runs in Qdrant by default, Postgres stays as the fallback

**Status:** Accepted; its Postgres fallback is superseded by [0024](0024-search-runs-only-in-qdrant.md)   **Date:** 2026-12-28
**Decided by:** owner (to switch, after seeing the results), agents (the details)   **Confidence:** medium
**Supersedes:** [ADR 0012](0012-bm25-design-comparison.md) for where keywords are searched. Its Postgres index stays as the fallback.

## Context

[ADR 0022](0022-keyword-search-in-qdrant.md) was to move keyword search to Qdrant if a test written beforehand passed. It failed, and the verdict stands ([results](../benchmarks/qdrant-keyword.md)). At 1 million chunks, with four processors:

- Keyword search in Qdrant was slower than vector search in all three cases, the limit that was set.
- Ten books of 2,500 chunks held 5 searches a second, where 20 were required. Postgres also held 5.
- Ten books of 1,000 chunks held 40 and 57 searches a second, Postgres 10.
- One book held 40 and 80, Postgres 80 and 113.
- Answers found, memory and keeping both stores in step met their limits.

The owner saw these results and chose to switch all the same, because "both keyword and meaning searches happen at one place seems more manageable" (2026-12-28, [#618](https://github.com/phuchaitt3/book-rag-app/issues/618)). This is the owner's decision made after seeing the results, not a pass of the test.

## Options considered

- **Qdrant by default, Postgres kept as a fallback.** One store answers both searches. Better for many small books, worse for one book, and the limit at ten large books stays.
- **Keep Postgres (ADR 0012), as the test's rule said.** No change to run; two stores answer a question.
- **Ten one-book searches in Postgres, merged** (option B of ADR 0022). Not tested at this size.

## Decision

Keyword search runs in Qdrant unless set otherwise. Postgres keeps the texts, makes the search words, keeps its own keyword index and remains the way back. Removing the old search comes after the switch has run cleanly ([#625](https://github.com/phuchaitt3/book-rag-app/issues/625)).

## Why

One place for both searches is easier to run, in the owner's judgement. Option B is not planned. A measured reason to go back would be a target missed in Qdrant that Postgres meets.

## Consequences

- An existing install gets a second collection, which the worker fills from Postgres. Until a book is copied, questions about it get "search is unavailable"; the [runbook](../operations/runbook.md#moving-an-existing-stack-to-qdrant) fills it first to avoid that.
- The disk holds the vectors twice until the old collection is deleted.
- If vector search is set back to Postgres and keyword search is not set, keyword search goes back with it.
- The ranking changes a little, and Qdrant needs more memory (ADR 0022, "Consequences").
- The keyword index in Postgres is still written on every upload, until #625.

## Change log

- 2026-12-28: accepted ([#618](https://github.com/phuchaitt3/book-rag-app/issues/618)).
- 2026-12-29: the Postgres keyword search, its index and both settings are removed ([ADR 0024](0024-search-runs-only-in-qdrant.md)).
