# Postgres settings for chats over ten large books

Measured 2026-12-25 ([#521](https://github.com/phuchaitt3/book-rag-app/issues/521)). Question: can a setting of Postgres itself fix search over ten large books, or is a split by book or Qdrant next? Targets, candidates and the rule were written before any run, in [PREREG-521.md](../../experiments/index-settings/PREREG-521.md), and not changed afterwards.

## Result

**No candidate passes at every size, so nothing ships by the rule, and the owner chooses between a split by book and Qdrant.** The owner chose Qdrant on 2026-12-26 ([#561](https://github.com/phuchaitt3/book-rag-app/issues/561)). Both candidates meet every target at 200,000 and 500,000 chunks, in both runs. At 1,000,000 each fails one case, in both runs.

| Candidate | What it changes | 200,000 | 500,000 | 1,000,000 |
|---|---|---|---|---|
| Index | the vector index is always used for chats over several books, and may return rows slightly out of order (`relaxed_order`) | passes | passes | **fails in B** |
| Inline | the same order, vectors stored in the table row; Postgres chooses between the index and an exact read | passes | passes | **fails in C** |

A is a chat over one book of 1,000 chunks, B over ten books of 1,000, C over ten books of 2,500. Targets, for each case in both runs: recall@30 (the share of the true 30 nearest chunks that the vector search returns) at least 0.95, p95 of the whole search at most 300 ms at 5 searches a second, no errors. Each case had 1,500 searches per run.

## Why they fail at 1,000,000

This part was worked out after the results were seen, so it explains the outcome and does not change it.

- **Both: a slow start.** The failing case is each time the first one that uses the vector index: B for "index", C for "inline", whichever candidate ran first. In the first minutes searches took 30 s and more, and many gave up waiting for a database connection.
  - In three of the four failures the same case then recovered: its median was 0.1 to 0.2 s in the last 90 s of the 300 s. In the fourth ("index", run a) it was still 4 to 6 s in the last 60 s.
  - Likely, not proven: the index (8.2 GB) was not in memory yet and had to be read from disk. The processors were not full (1.3 to 1.7 of 4 threads busy). Disk reads were not recorded. [pgvector-scale.md](pgvector-scale.md) saw a similar slow start at this size.
  - The 300 searches sent before each case to warm it up were not enough at this size.
- **"Index" also misses too much in B.** A failed search counts as 0 in the recall. Over the answered searches only, recall was 0.929 in both runs (977 and 1,156 searches). In run b it would stay under 0.95 even if every failed search had been perfect (0.945). A warm start would not fix that.
- **"Inline" has no such second miss.** Over the answered searches, recall in C was 0.960 and 0.958 (1,106 and 1,289 searches). Whether it passes from a warm start was not measured.

## All figures

Two figures are runs a and b. "Processor" is the time Postgres used per search. "Rate" is the highest number of searches a second with p95 at most 300 ms. Qdrant's rates are from [qdrant-compare.md](qdrant-compare.md), on the same processor model. Bold misses a target.

| Size | Case | Candidate | Recall | p95 ms | Processor ms | Rate | Rate, Qdrant |
|---|---|---|---|---|---|---|---|
| 200,000 | A | index | 1.0, 1.0 | 22, 23 | 18, 18 | 57, 57 | 113, at least 113 |
| | | inline | 1.0, 1.0 | 17, 20 | 13, 15 | 80, at least 113 | |
| | B | index | 0.971, 0.973 | 52, 61 | 40, 46 | 28, 28 | 40, 57 |
| | | inline | 0.972, 0.971 | 56, 56 | 44, 44 | 28, 28 | |
| | C | index | 0.956, 0.957 | 34, 40 | 31, 35 | 40, 40 | 40, 57 |
| | | inline | 0.963, 0.955 | 38, 40 | 34, 34 | 40, 40 | |
| 500,000 | A | index | 1.0, 1.0 | 25, 28 | 18, 20 | 57, 40 | 113, 40 |
| | | inline | 1.0, 1.0 | 45, 59 | 16, 21 | 113, 113 | |
| | B | index | 0.967, 0.965 | 83, 95 | 79, 89 | 14, 14 | 20, 20 |
| | | inline | 1.0, 1.0 | 86, 84 | 77, 78 | 14, 14 | |
| | C | index | 0.968, 0.966 | 75, 91 | 68, 76 | 14, 14 | 20, 20 |
| | | inline | 0.969, 0.966 | 92, 83 | 75, 71 | 20, 5 | |
| 1,000,000 | A | index | 1.0, 1.0 | 91, 84 | 30, 29 | 57, 57 | 80, 113 |
| | | inline | 1.0, 1.0 | 119, 97 | 45, 40 | 28, 40 | |
| | B | index | **0.605, 0.716** | **109,702, 92,212** | 263, 218 | 0, 0 | 10, 10 |
| | | inline | 1.0, 1.0 | 243, 190 | 157, 128 | 5, 5 | |
| | C | index | 0.960, 0.958 | 171, 142 | 161, 135 | 5, 5 | 10, 10 |
| | | inline | **0.708, 0.823** | **110,075, 91,190** | 208, 202 | 0, 0 | |

Errors in the two failing cases, vector and keyword search together: 1,200 and 842 (index, B), 836 and 448 (inline, C). There were none elsewhere.

**Capacity.** The rule asks whether Qdrant sustains at least 3 times the rate, in the case where the candidate is slowest.

- **200,000:** no, for both candidates.
- **500,000:** no for "index"; not decided for "inline", whose two runs disagree (5 and 20 a second in C).
- **1,000,000:** yes for both, because a case that fails counts as rate 0. In B and C, where the candidate passed, Postgres held 5 a second and Qdrant 10.

**Against what the app ships today** (measured in #491, same processor model): in C, recall rises from 0.89 to 0.96 at 200,000 chunks, and p95 falls from 2.3 and 1.2 s to 0.08 to 0.09 s at 500,000. The order of the rows is what lifts the recall: a longer candidate list added only about 0.01 in the screening.

## What shipping one would cost

- **Rows slightly out of order do no harm in the app** (read in the code, not measured). The vector list is merged with the keyword list by rank, and the reranker then scores the best of the merged list.
- **"Index"** needs a way to force the index for chats over several books only. For one book, forcing it was slower and less accurate ([pgvector-scale.md](pgvector-scale.md)).
- **"Inline"** needs a migration that rewrites the table and locks it meanwhile. Table and indexes grow from 18.8 to 21.7 GB at 1,000,000 chunks.

## Setup

- **Machine:** six Kaggle CPU sessions, one per size and run: Intel Xeon 2.20 GHz, 2 physical cores (4 threads), 33.7 GB of memory. All had the processor model of #491, which the rule requires.
- **Postgres, data, queries and rate steps:** those of [qdrant-compare.md](qdrant-compare.md). Both candidates use `ef_search` 40, chosen in a screening on separate queries.
- **Order:** run a measured "index" first, run b "inline" first. Postgres was restarted before each candidate, and the vector index built after that.
- **Run time:** 66 and 66 min at 200,000 (70 expected), 76 and 75 at 500,000 (80), 115 and 108 at 1,000,000 (110).

## How far to trust this

- **Recall is close to the target.** The lowest passing value is 0.955 against 0.95.
- **The queries are passages, not user questions,** which is easier for a vector index.
- **These books are larger than today's.** The one real book has 359 to 392 chunks, so ten such books cover about 4,000 chunks, not 25,000.
- **A small server has less memory** and would read from disk at a smaller size than here.
- **Not tested:** a split by book, half-precision vectors, other build settings of the index.

## Rerun

```
python scripts/kaggle_run.py build index-full-1m-a
python scripts/kaggle_run.py push index-full-1m-a
python scripts/kaggle_run.py wait index-full-1m-a
python experiments/index-settings/judge.py
```

The same for `1m-b`, `500k-a`, `500k-b`, `200k-a` and `200k-b`. The last command applies the rule to the files in [experiments/index-settings/results](../../experiments/index-settings/results), which hold the raw results and every latency. The full runs were built from commit `f8985eb`. Check that commit out first: the app has since dropped its vector index in Postgres and the search settings that go with it (#561), so newer code measures something else.
