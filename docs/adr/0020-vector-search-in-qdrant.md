# 0020: Vector search moves to Qdrant, a copy that Postgres can rebuild

**Status:** Accepted (in use since 2026-12-26, [#561](https://github.com/phuchaitt3/book-rag-app/issues/561))   **Date:** 2026-12-26
**Decided by:** owner (Qdrant, and the plan), agents (the details)   **Confidence:** high for Qdrant at 1 million chunks, medium for the check's interval
**Supersedes:** the vector part of [ADR 0002](0002-postgres-pgvector-hybrid-search.md). Keyword search, texts and all other data stay in Postgres.

## Context

ADR 0002 kept vectors in Postgres until a measurement calls for something else. Two tests on synthetic chunks now do. The case that decides is a chat over ten books of 2,500 chunks; the target is 95% of searches within 300 ms at 5 searches a second, with recall@30 of at least 0.95.

- **Postgres as it is** misses that case at 200,000 chunks (recall 0.89), 500,000 and 1 million (too slow). Better index settings repair it up to 500,000 chunks, not at 1 million ([index-settings.md](../benchmarks/index-settings.md)).
- **Qdrant** met every target at all three sizes, in both runs ([qdrant-compare.md](../benchmarks/qdrant-compare.md)).
- **Two stores drift apart.** When Qdrant was killed in the middle of a write it lost nothing it had confirmed, but 500 chunks were then in Postgres only (same page).

[ADR 0008](0008-qdrant-vector-search-experiment.md) rejected Qdrant in November because it was slightly slower. That test had 359 chunks of one book, where any store is fast. It says itself that it does not cover large sizes, so its result stands and does not apply here.

Nothing is deployed and the one real book has about 400 chunks. The reason to move now is the project's first goal, growth without a redesign, not a problem readers have today.

## Options considered

Where to search:

- **A. Qdrant.** Measured to meet the targets. One more service to run and a second store to keep in step.
- **B. Postgres with better index settings.** Nothing new to run, and enough up to 500,000 chunks. Fails at 1 million.
- **C. Postgres, split by book.** Keeps one store. Not measured.
- **D. FAISS.** Fast, but a library: every API copy and worker would hold its own index and keep it current.

Where the vectors live:

- **E. In both stores.** Qdrant can be refilled from Postgres. Costs about 4 GB per million chunks (calculated).
- **F. In Qdrant only.** Saves that space. A lost Qdrant then means a backup to restore, or embedding every book again: up to about 29 hours for 200,000 chunks (calculated from one book).

How a gap is closed:

- **G. Write each vector to both stores as it is made.** Qdrant is current at every moment, at the price of one small write per chunk and half-copied books after every interruption.
- **H. Copy a finished book in one step, and check regularly.** One operation serves uploads, repairs and the move. A gap that appears later lasts until the next check.

## Decision

Vector search runs in Qdrant (A). Postgres keeps every vector and stays the source of truth (E); only its vector index is removed. A book's vectors are copied to Qdrant as the last step of its upload, and the job is marked succeeded only after Qdrant has confirmed them; a check every 5 minutes copies again whatever is missing (H).

## Why

**E over F,** because it makes Qdrant disposable. It needs no backup, moving to it and refilling it are the same operation, and going back stays possible. Refilling 200,000 chunks took about 3 minutes. Total disk still falls, from about 12 to 8.5 GB per million chunks (calculated), because the Postgres index alone takes 8.2 GB and Qdrant 4.4 GB with its vectors.

**H over G,** because the job row already decides whether a book is ready ([ADR 0019](0019-celery-and-the-job-row-decides.md)). An interrupted copy leaves the job unfinished, the book is refused for questions, and the existing repair runs it again. Nothing new has to remember what was half done.

**The check** covers what no job sees: a Qdrant that lost its disk, or a delete that did not reach it. It compares the number of chunks per finished book. The 5 minutes is the agents' judgement; the check's cost at 1 million chunks is measured before the switch.

The choice of A would change if the code that ships misses the targets that the test code met. Then Postgres stays the default and the question is open again.

## Consequences

- One more service to run and watch, on the app's own network only, because Qdrant has no login by default. It needs no backup.
- **Ownership is still checked in Postgres.** Qdrant holds chunk id, vector and book id. Postgres loads the texts and drops what the user does not own, so moving a book to another account changes one store.
- **When Qdrant is away,** questions get "search is unavailable" and uploads wait up to 10 minutes before the job counts as failed once. Answering from keywords alone was rejected: it could say "not in the book" when it is.
- **After Qdrant lost data,** a chat can miss passages until the check has repaired the book. If Qdrant returns nothing for finished books, the app refuses instead of answering.
- Equal counts can hide different contents, for example after Postgres is restored from an old backup. A full rebuild, which compares every id, follows such a restore.
- **Switching and going back** are one setting. Without its index Postgres compares every chunk of the chosen books, which it already chose to do from 500,000 chunks on in the case that decides: exact, about 0.2 s (median), but over the target at p95 ([measured](../benchmarks/qdrant-compare.md#why-postgres-misses-and-what-that-says-about-the-fix)). Only a version from before the removal needs the index again: about 1.5 minutes at 200,000 chunks, 10 minutes at 1 million (measured).
- One search effort serves all sizes, the more thorough of the two the test chose between. Up to 20,000 chunks in the chosen books, Qdrant compares every chunk instead, because its index misses chunks when a search covers several small books ([trial](../../experiments/qdrant-ships/PREREG-561.md#small-books-a-trial-that-chooses-the-setting-before-any-full-run)).
- Postgres still sets the pace: at 1 million chunks it used 88 to 102 ms of processor time per search for keywords and texts, Qdrant 7 ms.
- Changing the embedding model ([#514](https://github.com/phuchaitt3/book-rag-app/issues/514)) must refill Qdrant too, and the agreement between stores ([#516](https://github.com/phuchaitt3/book-rag-app/issues/516)) now covers one more.
- Next step as load grows: the keyword search in Postgres, not Qdrant, is expected to be the first limit.

## Change log

- 2026-12-26: written before the build ([#561](https://github.com/phuchaitt3/book-rag-app/issues/561)).
- 2026-12-26: searches over few chunks compare every one of them (Consequences). In a trial at 500,000 chunks, ten books of 100 chunks had a recall of 0.17 through the index. The decision is unchanged.
- 2026-12-26: Qdrant is the default. The code that ships met every target in both runs at each size ([qdrant-ships.md](../benchmarks/qdrant-ships.md)), and the check stays at every 5 minutes. The Postgres index is removed in a change of its own.
- 2026-12-26: `postgres` stays as a setting, for the way back and for programs outside Docker (the [MCP server](../mcp.md)), which cannot reach Qdrant because its port is not published.
- 2026-12-26: the Postgres index is gone (migration 0011), and with it the setting that kept it from returning too few chunks. Going back does not wait for a rebuild, as this record said before: Postgres reads the chosen books exactly (Consequences). The migration does not refuse a stack that still searches in Postgres, because its answers stay right. Whether that search stays for good is [#581](https://github.com/phuchaitt3/book-rag-app/issues/581).
- 2026-12-29: the `postgres` setting is removed; search runs only in Qdrant ([ADR 0024](0024-search-runs-only-in-qdrant.md)).
- 2026-12-29: "could say "not in the book" when it is" (Consequences) means the fixed reply of a refusal. The replies now speak only about what the search found ([#635](https://github.com/phuchaitt3/book-rag-app/issues/635)); the decision is unchanged.
