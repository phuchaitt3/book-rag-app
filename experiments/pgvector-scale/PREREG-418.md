# Pre-registration: pgvector search at up to 1 million chunks (#418)

Written 2026-12-24, before any full run. Smoke runs (2,000 and 20,000 chunks) only look for bugs; nothing from them is a result. A target, case or rule changed after a full run has been seen makes the affected result exploratory, and the result page says so.

Plan: Opus 5.6, 2026-12-24, re-analysed against the code on main ("Plan re-check before the pre-registration" on #418).

## Question

Up to how many chunks does the app's search in Postgres, as it ships, stay accurate and fast enough? [ADR 0002](../../docs/adr/0002-postgres-pgvector-hybrid-search.md) keeps pgvector on estimates only and names no latency target. The result replaces the estimate with a measured size, and the first limit hit names the next step. The wording of this decision is proposed; the owner has not confirmed it.

## Setup

- **Sizes:** 200,000, 500,000 and 1,000,000 chunks, in one run, because growth between sizes compares only on one machine.
- **Data:** Vietnamese Wikipedia passages of at least 200 characters with ready-made vectors of 1,024 numbers (Cohere multilingual v3; the app uses bge-m3, which has the same length). All passages are different.
- **Books:** one of 100,000 chunks, ten of 2,500, the rest of 1,000. The one real book has 359 to 392 chunks, so 1,000 is on the hard side for a search that reads a whole book.
- **Search:** the app's own search code, migrations and settings, vector and keyword search at the same time, 30 results each.
- **Queries:** passages held back from the table (vector), and their first ten words (keyword).
- **Machine:** two Kaggle CPU sessions at the same time, one per copy, with query seeds 418 and 419. The run records processor, cores and memory. Postgres 17 with 10 GB of its own cache, pgvector 0.8.7 and pg_textsearch 1.6.1, the versions the app ships; the run stops if they differ.

## Cases

| Case | Search over | Judged |
|---|---|---|
| A | one normal book | yes |
| B | ten normal books (the most the app allows per chat) | yes |
| C | the ten books of 2,500 chunks | yes |
| D | the one book of 100,000 chunks | no, stress case |
| E | A to C with the vector index forced: default limits, then 100,000 rows with 50 times the memory limit; 100 queries each, every search planned again | no, explains the choice of plan |
| F | everything, no book filter | no, the app does not offer it |

A to C run at 5 searches per second: 300 searches at the two smaller sizes, 1,500 at the largest.

## Targets, for each of A, B and C

1. **Recall@30** of the vector search against an exact scan of the same rows: mean at least 0.95 (the limit of ADR 0008). Scores within 0.00001 of the 30th count as equal. A failed search counts as 0.
2. **p95 of the whole search** (vector and keyword together): at most 300 ms. The load test allows 1.0 s to the start of an answer, which also covers embedding the question, reranking and waiting. The share of 300 ms is a judgement, not a measurement; a measured budget for the other steps would change it.
3. **No errors** in either search.

## Rule

- A size passes only if every target holds in both copies. If only one copy passes, the size is **borderline**, not a pass. If a copy stopped before measuring A, B and C at a size, that size is **not measured**. `judge` in `bench_lib.py` applies this rule.
- The point value of p95 decides; its 95% interval is reported next to it.
- The answer is the largest size that passes with every smaller size passing too.
- The limit hit first names the next step: memory, then smaller vectors; latency of a whole-book scan, then partitioning by book; recall, then index settings, then a dedicated store.

## Reported without a target

- Build time and size of each index, memory used.
- Pages of 8 kB read per search (10 plans per case), which predicts behaviour on a server with less memory.
- Which index the measured searches used, from Postgres's own counters. The saved plans cannot show this: they are made afresh, while the app's connections may reuse a cached plan. In the smoke run at 20,000 chunks the saved plans of case D chose the vector index, but all 50 measured searches read the whole book.
- Time to insert a new 1,000-chunk book into the live indexes: three books per size, each rolled back.
- Case A at 5, 20 and 50 searches per second at the largest size.
- p99 only where at least 1,000 searches were made.

## Limits known in advance

- The queries are passages, not user questions, which is easier for the vector index (matters for E and F).
- The program that sends the searches shares the processor with the database.
- The machine has about 32 GB of memory; a small server would read more from disk.
- The interval of p95 treats searches as independent; searches that overlap are not, so it is somewhat too narrow.
- Safe-write settings are off (this is a throw-away database), so insert times are lower than in production.

## Stop

A copy stops, keeping its results, after 5 hours, under 2 GB of available memory or under 5 GB of free disk. Expected time per copy: 2 to 3.5 hours (rough guess, projected before the keyword search changed).

## Changed before any full run

2026-12-24, after the smoke runs: the app's pgvector version (the first smoke runs had 1.0.0); case E plans every search again, because with cached plans the forced searches went back to the exact read after a few calls; the index counters. No target, case or rule changed.

## Added after the first full runs stopped (2026-12-24)

Written after the results of copy a at 200,000 and 500,000 chunks had been read, before those of copy b were read and before any result at 1,000,000 existed.

- **What happened:** the load for the largest size failed in copy a after 41 minutes: `word is too long (9668 bytes, max 2047 bytes)`. One Wikipedia passage holds an unbroken string of 9,668 bytes, and the app's `bigram_tsvector` cannot make a word pair of it. The two smaller sizes were complete.
- **Change:** unbroken strings of more than 1,000 bytes are removed from the text (`drop_overlong_words`). No row or vector changes, so the smaller sizes keep their data. The number of changed texts is recorded. No target, case, seed or rule changes.
- **Second run:** both copies run again in full. The largest size is judged on this second run only, the first one that measures it.
- **The two smaller sizes** then have up to four copies. The rule stays as strict as before: a size passes only if every copy that measured it passes, fails if every copy misses a target, and is borderline otherwise. All copies are reported.
- **Version 2 on Kaggle does not count.** Both copies were first started again at 15:05 with the old package, by mistake: `push` does not rebuild it. They must fail at the largest size like the first run. Their results are not read and not used. The second run is version 3, whose result files hold `texts_with_overlong_words`.
