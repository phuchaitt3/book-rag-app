# 0022: Keyword search moves to Qdrant, next to the vectors

**Status:** Rejected: the test failed ([results](../benchmarks/qdrant-keyword.md))   **Date:** 2026-12-28
**Decided by:** owner (try Qdrant first; ship only if the test passes), agents (the details)   **Confidence:** medium
**Would have superseded:** [ADR 0012](0012-bm25-design-comparison.md), which stays. Keyword search stays in Postgres.

## Context

A chat over several books ranks passages of the whole library and drops the other books afterwards, because `pg_textsearch` filters inside its index only by words. At 1 million chunks a search over ten books of 1,000 chunks takes a median of 94 to 96 ms, against 17 to 18 ms for the vector search next to it, and only 10 such searches a second hold ([measured](../benchmarks/qdrant-ships.md), Kaggle, 4 processors). No target is missed today. The reason is growth: [ADR 0020](0020-vector-search-in-qdrant.md) expects this search to be the first limit.

Usual practice for many small tenants is one shared index with the tenant's filter applied inside the ranked search ([Qdrant](https://qdrant.tech/documentation/manage-data/multitenancy/), [ParadeDB](https://docs.paradedb.com/documentation/filtering); more in #618).

## Options considered

- **A1. Qdrant's full-text index with BM25.** Follows the practice, and Qdrant recommends it for BM25. The app already runs Qdrant. Needs version 1.21.0, and much memory while the index is built.
- **A2. Qdrant's sparse vectors.** Each word is a number with a weight. Built with less than half the memory of A1 in a small check. The app must turn words into numbers and supply the average chunk length itself.
- **B. Ten one-book searches in Postgres, merged.** Same ranking as today, and its reads did not grow with the library. 6 to 7 times slower at 20,000 chunks, not measured above 200,000.
- **C. `pg_textsearch` 1.7.0 with marker words.** A small change. Its makers report faster filtered ranking; going back is hard, because it writes a new index format.

## Decision

Keyword search runs in Qdrant's full-text index (A1), if the test in [PREREG-618.md](../../experiments/qdrant-keyword/PREREG-618.md) passes. A chunk's search words are stored in the same Qdrant point as its vector. Postgres keeps making those words, with the functions of today, and keeps the texts and the ownership check.

## Why

**The checks before building passed** (2026-12-28, [details](../../experiments/qdrant-keyword/PREREG-618.md#what-the-checks-found)). Qdrant splits prepared text only at spaces, so words, word pairs and Vietnamese accents arrive unchanged, and its ranking equalled a plain BM25 in all 205 queries. The book filter runs inside the ranked search.

**Version 1.21.0, not today's 1.20.0.** In 1.20.0 the filter is inside the search, but every passage that holds a query word is still visited, so a search in one book is the slowest. 1.21.0 goes directly to the chosen books' chunks when they are few ([change](https://github.com/qdrant/qdrant/pull/11615)).

**One point for both,** because the existing copy, check and delete then cover keywords too, and the two cannot drift apart.

**Statistics over the whole library, as today.** Per-book statistics work as well, but which ranks better is a question of its own ([#422](https://github.com/phuchaitt3/book-rag-app/issues/422)). Changing both at once would hide the cause of a difference.

**If A1 fails:** only because of memory, A2 is tried. For any other reason B is recommended before C: its ranking is known to equal today's, and it can be undone by a revert.

## Consequences

- **The ranking changes a little.** Today's index splits hyphenated names a second time and counts "giao" and "châu" of "giao-châu" twice. Qdrant counts them once. In the check, 85% of the first 30 passages were the same. The test therefore judges answers found, not only speed.
- **Building the index needs far more memory than using it:** 1.9 GB for 40,000 chunks, and 27 MB after a restart with the index on disk (made-up chunks, laptop). The need at 1 million is unknown and is the main risk.
- **Existing points have no words.** The check every 5 minutes counts chunks, so it would not notice. The move fills a new collection from Postgres.
- Searches over many chunks still visit every match: the shortcut of 1.21.0 ends at 4,999 chosen chunks in one segment (a part of the collection).
- Keyword search then also stops when Qdrant is away. Questions already do ([ADR 0020](0020-vector-search-in-qdrant.md)).
- Qdrant's upgrade also touches vector search, so the test repeats its targets.
- After a pass, the keyword index in Postgres and the special database image go. The words still come from built-in Postgres functions, so [#505](https://github.com/phuchaitt3/book-rag-app/issues/505) (an upload failing on text without spaces) stays and needs its own fix.

## Outcome

The test failed in both runs at 1 million chunks: keyword search in Qdrant was slower than vector search in all three cases, and ten books of 2,500 chunks held 5 searches a second where 20 were required. It did meet the limits on answers found, memory and keeping both stores in step, and it was much faster than Postgres for ten books of 1,000 chunks ([results](../benchmarks/qdrant-keyword.md)).

Memory did not fail, so by the rule written before the test option B (ten one-book searches in Postgres, merged) is next, not A2. B has not been tested at this size. The setting that switches on the Qdrant search stays off until [#625](https://github.com/phuchaitt3/book-rag-app/issues/625) removes it or the other one.

## Change log

- 2026-12-28: proposed after the checks, before any build ([#618](https://github.com/phuchaitt3/book-rag-app/issues/618)).
- 2026-12-28: rejected after four full runs.
- 2026-12-28: the owner switched the default after seeing the results ([ADR 0023](0023-keyword-search-in-qdrant-by-default.md)). The test verdict stays "failed" (#618).
