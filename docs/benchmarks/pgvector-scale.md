# pgvector at 200,000, 500,000 and 1 million chunks (#418)

DRAFT, not yet checked figure by figure. Plan, targets and rule, fixed first: `experiments/pgvector-scale/PREREG-418.md`.

## In short

**No size passes every target.** The case that fails first is a chat over ten large books (2,500 chunks each, about six times the one real book). For one or ten books of 1,000 chunks, the search meets every target up to 500,000 chunks in all four copies, and fails at 1 million with ten books.

| Size (copies) | A: one book of 1,000 | B: ten books of 1,000 | C: ten books of 2,500 | Verdict |
|---|---|---|---|---|
| 200,000 (4) | recall 1.0, p95 30 to 34 ms | recall 1.0, p95 88 to 104 ms | **recall 0.900 to 0.912**, p95 40 to 53 ms | fail |
| 500,000 (4) | recall 1.0, p95 33 to 43 ms | recall 1.0, p95 100 to 125 ms | recall 1.0, **p95 2.4 to 7.8 s** (median 0.17 to 0.20 s) | fail |
| 1,000,000 (2) | recall 1.0, p95 126 and 183 ms | recall 0.997 and 0.956, **p95 38 and 49 s, 9 and 169 failed searches** | recall 1.0, **p95 5.2 s and 348 ms** | fail |

Targets, each case in every copy: recall@30 at least 0.95, p95 at most 300 ms at 5 searches per second, no errors. 300 searches per case at the two smaller sizes, 1,500 at the largest.

## Why each limit is hit

- **200,000, recall (C).** Postgres picks the vector index, which misses about one in ten of the true 30 best. Raising its scan limits changed nothing (same recall, same pages read).
- **500,000, latency (C).** Postgres picks the exact read of all 25,000 rows, so recall is 1.0 and most searches take about 0.2 s. Each of the four copies had one stall in its 60 s (39 to 51 searches in a row over 1 s in the three copies looked at). Cause not found. At 1 million, copy a had one such stall in 300 s; copy b had 4 searches over 1 s.
- **1,000,000, memory (B).** Table and indexes take 18.8 GB, the database's own cache 10 GB. In both copies almost no search finished in the first 25 to 30 s, then times fell back to 0.1 s after about 100 s (copy a) and 130 s (copy b). Likely, not proven: each search reads ten other books, so the first ones read most of the table back from disk after the case before had filled the cache with the vector index. Adding a book fits this: 83 to 302 s, against 7 to 9 s at the smaller sizes.

## Not judged

- Forcing the vector index (E) in case C gives recall 0.87 to 0.92 at every size: faster than the exact read, not accurate enough.
- One book of 100,000 chunks (D): recall 0.90 to 0.95 at 500,000 and above, p95 0.6 to 0.8 s.
- No book filter (F), recall at `ef_search` 40, 100 and 200: 0.90 to 0.94, 0.96 to 0.98, 0.98 to 0.99.
- 20 searches per second at 1 million: median 5.8 and 17 s, so far past the limit.
