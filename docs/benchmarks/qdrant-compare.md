# Qdrant against pgvector at 200,000, 500,000 and 1 million chunks

Measured 2026-12-24 ([#491](https://github.com/phuchaitt3/book-rag-app/issues/491)). Question: should vector search move from Postgres (pgvector) to Qdrant, and from what size? Targets, cases and the switching rule were written before any run, in [PREREG-491.md](../../experiments/qdrant-compare/PREREG-491.md).

## Result

**No switch yet, at any size: the rule asks for the cheaper Postgres fix to be tested first ([#521](https://github.com/phuchaitt3/book-rag-app/issues/521), index settings).** Qdrant met every target at every size in both runs. Postgres missed one, always in the same case: a chat over ten large books. If that miss survives #521, Qdrant is the measured alternative. **Update 2026-12-25:** it survives at 1,000,000 chunks only ([index-settings.md](index-settings.md)). The owner chose the move to Qdrant on 2026-12-26 ([#561](https://github.com/phuchaitt3/book-rag-app/issues/561)).

| Size | What Postgres misses (case C) | Qdrant in the same case | Outcome by the rule |
|---|---|---|---|
| 200,000 | recall 0.891 and 0.890 | 0.991 and 0.972 | test the cheaper fix |
| 500,000 | p95 2.3 and 1.2 s | 80 and 64 ms | test the cheaper fix |
| 1,000,000 | p95 8.1 and 6.8 s | 146 and 131 ms | test the cheaper fix |

Two figures are the two runs, a and b. Targets, for each case: recall@30 (the share of the true 30 nearest chunks that the vector search returns) at least 0.95, p95 of the whole search at most 300 ms at 5 searches a second, no errors. Each case had 1,500 searches per run. There were no errors.

The rule names two reasons to look beyond Postgres, and each counts only if both runs show it:

- **Need:** Postgres misses a target that Qdrant meets. True at every size, in case C only.
- **Capacity:** Qdrant sustains at least 3 times the search rate, in the case where Postgres is slowest. True at every size. At 200,000 chunks that is case B (10 a second against 40 and 57). At the larger sizes it is case C, where Postgres already fails at 5 a second, so this is the same miss as above and not a second finding.

## All figures

A is a chat over one book of 1,000 chunks, B over ten books of 1,000, C over ten books of 2,500. "Rate" is the highest number of searches a second with p95 at most 300 ms.

| Size | Case | Recall, Postgres | Recall, Qdrant | p95 ms, Postgres | p95 ms, Qdrant | Rate, Postgres | Rate, Qdrant |
|---|---|---|---|---|---|---|---|
| 200,000 | A | 1.0, 1.0 | 1.0, 0.999 | 20, 21 | 22, 18 | 28, 80 | 113, at least 113 |
| | B | 1.0, 1.0 | 0.988, 0.951 | 93, 81 | 52, 39 | 10, 10 | 40, 57 |
| | C | **0.891, 0.890** | 0.991, 0.972 | 38, 38 | 35, 29 | 40, 40 | 40, 57 |
| 500,000 | A | 1.0, 1.0 | 0.999, 0.998 | 27, 31 | 33, 31 | 57, 80 | 113, 40 |
| | B | 1.0, 1.0 | 0.963, 0.957 | 113, 91 | 84, 73 | 5, 10 | 20, 20 |
| | C | 1.0, 1.0 | 0.964, 0.983 | **2336, 1181** | 80, 64 | 0, 0 | 20, 20 |
| 1,000,000 | A | 1.0, 1.0 | 0.999, 1.0 | 95, 105 | 34, 46 | 57, 57 | 80, 113 |
| | B | 1.0, 1.0 | 0.956, 0.985 | 172, 148 | 163, 132 | 5, 5 | 10, 10 |
| | C | 1.0, 1.0 | 0.988, 0.988 | **8080, 6773** | 146, 131 | 0, 0 | 10, 10 |

Rates come in fixed steps (5, 10, 14, 20, 28, 40, 57, 80, 113, ...) of 30 s each, and one step up or down is within the spread between two runs. Case A shows more than that (28 and 80 for Postgres, 113 and 40 for Qdrant), so do not read a small difference there.

## Why Postgres misses, and what that says about the fix

- **200,000: it uses the vector index, which misses one in ten.** The index looks at a short list of candidates (40 by default). Without a book filter, a list of 200 raised recall from about 0.90 to 0.99 here, as in [#418](pgvector-scale.md). With the filter, the order of the rows helped and a longer list hardly did ([#521](index-settings.md)).
- **500,000 and more: it reads all 25,000 rows of the ten books instead.** That is exact but costs 237 to 368 ms of processor time per search, against 51 to 110 ms for both stores together in the Qdrant arm. The median is still 171 to 197 ms. The high p95 comes from stretches in which searches pile up: 80 to 225 of the 1,500 took over 1 s, in 2 to 4 stretches per run. What starts a stretch was not found.
- So a setting that makes the index accurate enough, and makes Postgres use it, could fix both. If it does not, one partition per book or a dedicated store is next.

**After a switch, Postgres would still set the pace.** In the Qdrant arm Postgres does the keyword search and loads the texts. At 1 million chunks it used 88 to 102 ms of processor time per search in case C, and Qdrant 7 ms.

## Keeping two stores in step

Tested at 200,000 chunks, in both runs. Qdrant was killed in the middle of writing a book.

- It was back in under 1 s, and no confirmed write was lost.
- 500 chunks were then in Postgres but not in Qdrant. Repeating the upload of that book repaired it, and so did a full rebuild from Postgres (about 3 min for 200,000 chunks). After each repair both held exactly the same ids.
- So a second store works, but the app would need the repeat and a check that finds such gaps. Postgres alone needs neither.

## Reported, not judged

| | 200,000 | 500,000 | 1,000,000 |
|---|---|---|---|
| Vector index on disk, Postgres / Qdrant with vectors | 1.6 / 0.9 GB | 4.1 / 2.2 GB | 8.2 / 4.4 GB |
| Build, Postgres (index only) | 86 and 93 s | 249 and 280 s | 551 and 589 s |
| Build, Qdrant (load and index) | 125 and 111 s | 247 and 255 s | 499 and 482 s |
| New book of 1,000 chunks found after, Postgres | 8 to 37 s | 8 to 9 s | 36 to 102 s |
| New book of 1,000 chunks found after, Qdrant arm | 2 to 3 s | 2 to 4 s | 2 to 3 s |
| One book of 100,000 chunks: recall, Postgres | 0.93 and 0.95 | 0.92 and 0.92 | 0.92 and 0.92 |
| One book of 100,000 chunks: recall, Qdrant | 0.98 and 0.96 | 0.96 and 0.98 | 0.98 and 0.99 |
| One book of 100,000 chunks: p95, Postgres | 0.70 and 0.66 s | 0.72 and 0.68 s | 3.7 and 4.5 s |
| One book of 100,000 chunks: p95, Qdrant arm | 54 and 38 ms | 53 and 57 ms | 43 and 48 ms |

Disk size is not a saving as it stands: the vectors also stay in the Postgres table in this test.

## Setup

- **Machine:** two Kaggle CPU sessions, one per run, 4 h each: Intel Xeon 2.20 GHz, 2 physical cores (4 threads), 33.7 GB of memory. In the rate steps the stores had one physical core and the programs sending the searches the other.
- **Postgres:** 17.12 with 10 GB of its own cache, pgvector 0.8.7, pg_textsearch 1.6.1, and the app's own search code and settings (HNSW `m` 16, `ef_construction` 64, `ef_search` 40).
- **Qdrant:** 1.20.0, one server, no compression, the same `m` and `ef_construction`. `hnsw_ef` 128 or 256, chosen per size and run on separate tuning queries; `full_scan_threshold` 500 KB, chosen in a trial before the full runs.
- **Order:** run a measured Postgres first, run b Qdrant first. Postgres was restarted before each arm.
- **Data and queries:** those of [pgvector-scale.md](pgvector-scale.md).

## How far to trust this

- **Qdrant was tuned and Postgres was not.** Qdrant's search effort and one index setting were chosen for these cases, while Postgres kept what the app ships. The comparison favours Qdrant for that reason, and #521 gives Postgres the same chance.
- **What was known before judging.** The chat that applied the rule (3c4abf) had seen two short summaries of the pgvector results of #418: one line in a merge conflict, and a comment on #491. The rule was fixed before both and was not changed. The rule is code (`judge_switch` in `compare_lib.py`) and leaves no room for judgement.
- **The test was changed several times after its smoke runs**, all before any full run. PREREG-491.md lists each change.
- **The queries are passages, not user questions,** which is easier for a vector index.
- **Both stores fit in memory.** A small server would read more from disk.
- **Postgres ran with safe-write settings off, Qdrant did not,** so load and build times favour Postgres.
- **These books are larger than today's.** The one real book has 359 to 392 chunks, so a chat over ten such books covers about 4,000 chunks, not 25,000. Qdrant's index does worse on small books than these figures show; the app therefore compares every chunk up to 20,000 ([trial for #561](../../experiments/qdrant-ships/PREREG-561.md#small-books-a-trial-that-chooses-the-setting-before-any-full-run)).

## Rerun

About 4 h per run on Kaggle's free CPU quota:

```
python scripts/kaggle_run.py build qdrant-full-a
python scripts/kaggle_run.py push qdrant-full-a
python scripts/kaggle_run.py wait qdrant-full-a
```

The same for `qdrant-full-b`. The full runs were built from commit `eea82c3`. Check that commit out first: the app has since dropped its vector index in Postgres and the search settings that go with it (#561), so newer code measures something else. Raw results and every latency are in [experiments/qdrant-compare/results](../../experiments/qdrant-compare/results).
