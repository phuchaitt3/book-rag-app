# pgvector at 200,000, 500,000 and 1 million chunks

Measured 2026-12-24 ([#418](https://github.com/phuchaitt3/book-rag-app/issues/418)). Targets, cases and rule were written before the full runs, in [PREREG-418.md](../../experiments/pgvector-scale/PREREG-418.md); its last section was added after the first run stopped and says what had been read by then. The result feeds [ADR 0002](../adr/0002-postgres-pgvector-hybrid-search.md).

## Result

**No size passes every target.** The case that fails first is a chat over ten large books (2,500 chunks each, about six times the one real book). With books of 1,000 chunks, one or ten per chat, the search meets every target up to 500,000 chunks in all four copies. At 1 million it fails with ten books.

| Size (copies) | A: one book of 1,000 | B: ten books of 1,000 | C: ten books of 2,500 | Verdict |
|---|---|---|---|---|
| 200,000 (4) | recall 1.0, p95 30 to 34 ms | recall 1.0, p95 88 to 104 ms | **recall 0.900 to 0.912**, p95 40 to 53 ms | fail |
| 500,000 (4) | recall 1.0, p95 33 to 43 ms | recall 1.0, p95 100 to 125 ms | recall 1.0, **p95 2.4 to 7.8 s** (median 0.17 to 0.20 s) | fail |
| 1,000,000 (2) | recall 1.0, p95 126 and 183 ms | recall 0.997 and 0.956, **p95 38 and 49 s, 9 and 169 errors** | recall 1.0, **p95 5.2 s and 348 ms** | fail |

Targets, for each case in every copy: recall@30 (the share of the true 30 nearest chunks that the vector search returns) at least 0.95, p95 of the whole search at most 300 ms at 5 searches per second, no errors. Each case had 300 searches at the two smaller sizes and 1,500 at the largest. An error is one failed vector or keyword query; each search makes one of both.

**Next step, by the rule set before the run:** recall is the first limit hit, so index settings come first ([#521](https://github.com/phuchaitt3/book-rag-app/issues/521), measured in [index-settings.md](index-settings.md): enough up to 500,000 chunks, not at 1,000,000), then a dedicated store ([#491](https://github.com/phuchaitt3/book-rag-app/issues/491) compares one).

## Why each limit is hit

- **200,000, recall (C).** Postgres picks the vector index, which misses about one in ten of the true 30 best. Letting it scan further changed nothing in this case: same recall, same pages read. A larger candidate list (`hnsw.ef_search`) was tried only without a book filter, where 200 instead of the default 40 raised recall from about 0.90 to 0.99.
- **500,000, latency (C).** Postgres now picks the exact read of all 25,000 rows, so recall is 1.0 and most searches take about 0.2 s. Every copy had one stall in its 60 s: 39 to 65 of the 300 searches took over 1 s, nearly all in a row. The cause was not found. At 1 million, copy a had a long stall (about 137 searches, 27 s) and a short one (17) in 300 s; copy b had 4 slow searches and no stall.
- **1,000,000, memory (B).** Table and indexes take 18.8 GB; the database's own cache is 10 GB. In the first 25 s only 4 searches finished in copy a and none in copy b. Times fell back to 0.1 s after about 100 and 130 s.
  - Likely, not proven: the case before had filled the cache with the vector index, and each search here reads ten other books, so the first searches read much of the table back from disk.
  - So the order of the cases plays a part. A restarted server would start just as cold, but one that had been running this load for some minutes would not.
  - Adding a book fits this explanation: 83 to 302 s, against 7 to 9 s at the smaller sizes.

The largest passing load is therefore not a number of chunks alone. It also depends on how many rows one chat covers and on whether the data fits in memory.

## Not judged

These had no target; the plan lists them as stress cases or background.

| | 200,000 | 500,000 | 1,000,000 |
|---|---|---|---|
| C with the vector index forced: recall | 0.88 to 0.92 | 0.87 to 0.89 | 0.89 to 0.91 |
| One book of 100,000 chunks (D): recall | 0.98 to 1.0 | 0.92 to 0.95 | 0.90 to 0.91 |
| D: p95 | 0.63 to 0.77 s | 0.63 to 0.72 s | 0.69 and 0.78 s |
| No book filter (F), `ef_search` 40: recall | 0.90 to 0.91 | 0.90 to 0.91 | 0.91 and 0.94 |
| F, `ef_search` 100: recall | 0.96 to 0.97 | 0.96 to 0.97 | 0.97 and 0.98 |
| F, `ef_search` 200: recall | 0.99 | 0.98 to 0.99 | 0.98 and 0.99 |
| Build the vector index | 81 to 96 s | 218 to 257 s | 578 and 645 s |
| Build the keyword index | 92 to 103 s | 219 to 242 s | 425 and 483 s |
| Table / vector index / keyword index | 1.9 / 1.6 / 0.3 GB | 4.7 / 4.1 / 0.7 GB | 9.4 / 8.2 / 1.3 GB |
| Add one book of 1,000 chunks | 7 to 8 s | 7 to 9 s | 83 to 302 s |

- **Pages read per search do not grow with the table** when Postgres reads the books exactly: about 4,500 pages (8 kB each) in case A, 45,000 in B and 113,000 in C. That is why A and B hold up while the data fits in memory.
- **More users at 1 million (case A, 60 s each):** at 20 searches per second the median was 5.8 and 17 s, so the limit is below that. At 5 per second the median was 110 and 161 ms, against 31 and 41 ms for the same case earlier in the run. The difference is not explained; a colder cache after the cases in between is one possible reason.

## Setup

- **Machine:** two Kaggle CPU sessions at the same time, one per copy: Intel Xeon 2.20 GHz, 2 physical cores (4 threads), 31 GB of memory. The first runs stopped while loading the largest size; both copies then ran again in full. So the smaller sizes have four copies and the largest has two, all on the same processor model.
- **Database:** Postgres 17.12 with 10 GB of its own cache, pgvector 0.8.7 and pg_textsearch 1.6.1, the versions the app ships. HNSW with `m` 16 and `ef_construction` 64, default `ef_search` 40.
- **Search:** the app's own search code and migrations, vector and keyword search at the same time, 30 results each.
- **Data:** Vietnamese Wikipedia passages with ready-made vectors of 1,024 numbers (Cohere multilingual v3; the app uses bge-m3, which has the same length). One book of 100,000 chunks, ten of 2,500, the rest of 1,000. Ten texts had an unbroken string over 1,000 bytes removed, because the app's keyword function cannot store it.
- **Queries:** passages held back from the table, and their first ten words for the keyword search. Copies a and b used different ones.

## How far to trust this

- **One kind of machine, with much memory.** A small server would read from disk sooner, so its limit is lower.
- **The queries are passages, not user questions.** That is easier for the vector index, so its recall on real questions may be lower.
- **The books are larger than the one real book** (359 to 392 chunks), which makes the exact read slower than today's use.
- **The program that sends the searches shares the processor** with the database. Case C needs an estimated 1.5 of the 2 cores, so it may be near the processor's limit.
- **The 300 ms target is a judgement,** a share of the 1 s to the start of an answer. A larger share would not change a verdict: the failing p95 values are 2.4 s and more, except copy b of case C at 1 million (348 ms), and 200,000 fails on recall.
- **The p95 figures of the stalled cases are not steady values.** They say that a stall happened, not how slow a normal search is.
- **Safe-write settings were off** (a throw-away database), so adding a book takes longer in production.

## Rerun

Each copy takes about 2 h on Kaggle's free CPU quota (1 h 53 min and 2 h 11 min here):

```
python scripts/kaggle_run.py build pgvector-full-a
python scripts/kaggle_run.py push pgvector-full-a
python scripts/kaggle_run.py wait pgvector-full-a
```

The same for `pgvector-full-b`. The counted run was built from commit `8a3ddd8`. Check that commit out first: the app has since dropped its vector index in Postgres and the search settings that go with it (#561), so newer code measures something else. Raw results and every latency are in [experiments/pgvector-scale/results](../../experiments/pgvector-scale/results); `run1` is the first run (two sizes), `run3` the second. Run 2 was started with an old package by mistake; it was not read. `judge` in `bench_lib.py` applies the rule to the result files.
