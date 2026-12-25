# Pre-registration: Postgres settings for chats over many large books (#521)

Written 2026-12-25, before any run of this test. The rules below are fixed before the screening; the full run starts only after the owner's yes. A target, case or rule changed after a full run has been seen makes the affected result exploratory, and the result page says so.

Plan: Opus 5.6, 2026-12-25, not checked by anyone else.

## Question

Can a setting of Postgres itself meet the search targets for a chat over ten large books, or is one partition per book or a dedicated store (Qdrant) next? The switching rule of [PREREG-491.md](../qdrant-compare/PREREG-491.md) asks for this test first. No result moves the search to another store by itself: that choice is the owner's.

## What is known

From [pgvector-scale.md](../../docs/benchmarks/pgvector-scale.md) and [qdrant-compare.md](../../docs/benchmarks/qdrant-compare.md), case C (ten books of 2,500 chunks):

- **200,000 chunks:** Postgres uses the vector index and finds 89% of the true 30 nearest chunks (target 95%).
- **500,000 and 1,000,000:** it reads all 25,000 rows exactly. Nothing is missed, but a search costs 237 to 368 ms of processor time and p95 is 1.2 s to 8.1 s (target 300 ms).
- **With the index forced,** C took 43 to 53 ms (median) at 500,000, with a recall of 0.88 to 0.89. In case A (one book) forcing it was slower and less accurate than the exact read, so it cannot be forced for every chat.
- **The exact read touches about 4.5 pages per chunk** (113,000 pages for 25,000 rows), because Postgres keeps a vector of 4 kB outside its row.

## Two candidates

| | What changes | Why it could work |
|---|---|---|
| **Index** | `hnsw.ef_search` above 40, `strict_order` or `relaxed_order`, and the app makes Postgres use the vector index when a chat covers many chunks | Without a book filter, 200 raised recall from 0.90 to 0.99. The pgvector README says relaxed order gives better recall |
| **Inline** | The vector is stored in the row (`SET STORAGE PLAIN`), with the same search effort as above; Postgres chooses the path | The exact read misses nothing, and this could make it cheaper. The pgvector README names it because the planner does not count storage outside the row |

"Inline" is not in the issue's list. It is added because it is as cheap as an index setting (one migration that rewrites the table, no change to the search) and aims at the cause of the slow case. Not tested here: half-precision vectors (the step for a memory limit), partitions per book (the next step if both fail), other values of `m` and `ef_construction` (they need a rebuild per value; tried only if the search effort falls short).

## Part 1: screening

One copy, on Kaggle's free processors, 200,000 and 500,000 chunks as two runs side by side; no size is compared with the other. Vector search only, one search at a time, 100 tuning queries per case and setting (the first 5 held-back queries of each book, which no judged case uses). Nothing from it is a result.

1. As shipped: A, B, C.
2. Index forced, for B and C: `ef_search` 40, 100, 200, 400, each with strict and relaxed order.
3. Without the vector index, so always the exact read: A, B, C, first as shipped, then with inline vectors.
4. Which path Postgres picks by itself at each search effort, with and without inline vectors.

**What goes to the full run**

- **Index candidate:** of the settings with a mean recall of at least 0.97 in B and C at both sizes, the one with the least Postgres processor time per search, averaged over B and C at 500,000. The margin over the target of 0.95 is there because one value must also hold at 1,000,000, which is not screened (own guess, nothing found). If none reaches 0.97, the candidate is dropped.
- **When the app forces the index:** in B and in C separately, only if that setting needs less processor time than the exact read of the storage as shipped, at both sizes. Never in A.
- **Inline candidate:** goes on if the exact read in C needs at most half the processor time of the storage as shipped, at both sizes (own guess: today's 237 to 368 ms must fall well under the 200 ms that one search may take of one core at 5 a second).
- If neither goes on, there is no full run, and the owner chooses between partitions and Qdrant.

## Part 2: full run (after the owner's yes)

Each candidate at 200,000, 500,000 and 1,000,000 chunks, two copies (query seeds 418 and 419, the second with the candidates in reverse order), one run per size and copy, side by side. Measured as in #491, with the same code: vector and keyword search together, cases A, B and C at 5 searches a second for 300 s, then the rate steps. Dropped: cases D and F and the Qdrant arm, which cannot change this decision. The shipped setting is not measured again: the targets are fixed numbers and it has two copies already.

**Targets** (those of #418 and #491), for each of A, B and C in both copies: mean recall@30 at least 0.95, p95 of the whole search at most 300 ms at 5 searches a second, no errors.

**Rule**

1. A candidate **fixes the need** when it meets every target at all three sizes.
2. It **fixes the capacity** when Qdrant's highest rate in #491 is less than 3 times its own, in the case where it is slowest, at all three sizes. Compared only if the processor model is the one of #491; otherwise not decided.
3. A candidate that fixes the need ships, as a change to the app and a note in [ADR 0002](../../docs/adr/0002-postgres-pgvector-hybrid-search.md). If both do, the one with less Postgres processor time per search at 1,000,000, averaged over A, B and C.
4. If the need is fixed and the capacity is not, the setting ships and the owner is told the rate at which Qdrant would pay off.
5. If no candidate fixes the need at every size, the result names the sizes it holds for, and the owner chooses between partitions per book and Qdrant.
6. If the copies disagree at a size, that size is not decided.

## Limits known in advance

- Queries are passages, not user questions, which is easier for a vector index.
- These books are larger than today's (359 to 392 chunks for the one real book). This is evidence about scale, not a problem of today.
- The machine has about 32 GB of memory; a small server reads more from disk.
- Safe-write settings are off, so writing times are lower than in production.
- Inline vectors make the row wider. The full run includes the keyword search, so a cost there shows.

## Stop

A run stops and keeps its results after its time limit (1 h for the screening, 5 h for the full run), under 2 GB of available memory or under 5 GB of free disk.
