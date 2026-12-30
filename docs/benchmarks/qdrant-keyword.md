# Keyword search in Qdrant at 200,000 and 1 million chunks

Measured 2026-12-28 ([#618](https://github.com/phuchaitt3/book-rag-app/issues/618)). Question: may keyword search move from Postgres to Qdrant ([ADR 0022](../adr/0022-keyword-search-in-qdrant.md))? Limits and the rule were written before any run, in [PREREG-618.md](../../experiments/qdrant-keyword/PREREG-618.md), and not changed after a full run was seen.

After these results the owner switched the default to Qdrant all the same ([ADR 0023](../adr/0023-keyword-search-in-qdrant-by-default.md), 2026-12-28). The verdict below is unchanged.

## Result

**Fail: keyword search stays in Postgres.** Both runs at 1 million chunks miss the same limits in the same cases, so no third run is needed.

| Limit, at 1 million chunks unless said | Run a | Run b |
|---|---|---|
| 1. Keyword median at most the vector median, case A (ms) | **missed**, 19.9 > 18.2 | **missed**, 16.5 > 15.6 |
| 1. The same, case B | **missed**, 26.6 > 22.6 | **missed**, 21.0 > 19.4 |
| 1. The same, case C | **missed**, 126.5 > 95.1 | **missed**, 85.2 > 75.3 |
| 2. Whole search: p95 at most 300 ms, no errors, vector recall at least 0.95 | met | met |
| 3. At least 20 searches a second, case B | met, 40 | met, 57 |
| 3. The same, case C | **missed**, 5 | **missed**, 5 |
| 4. Both stores hold the same chunks (both sizes) | met | met |
| 5. The fill ends without running out of memory (both sizes) | met | met |
| 6. Answers found, 208 questions (run once, on a laptop) | met | |

- **Where Qdrant is better:** ten books of 1,000 chunks at 1 million (case B). The keyword median falls from 95 to 108 ms to 21 to 27 ms, and the rate that holds rises from 10 to 40 and 57 a second.
- **Where it is not:** ten books of 2,500 chunks (case C). Both searches hold only 5 a second, and Qdrant's processor time per search is as high as Postgres' or higher. What the saved runs show about the cause: [below](#why-case-c-fell-from-10-to-5).
- **Case A** misses by 0.9 and 1.7 ms. The verdict does not rest on it: case C misses both its limits clearly.
- **At 200,000 chunks,** which limits 1 to 3 do not judge, Qdrant's keyword part is slower than Postgres' in most cells. The two runs differ a lot in cases B and C (61 and 25 ms, 71 and 24 ms), so those figures are weak.
- **Answers found:** Hit@5 with Qdrant minus Postgres is +1.0 points without the reranker (interval 0.0 to 2.4) and 0.0 with it, one book chosen. With ten books chosen and no reranker it is -0.5 (85.6 against 86.1, interval -2.4 to 1.0). Ten books with the reranker was **not measured**: the reranker server reached its time limit ([quality.json](../../experiments/qdrant-keyword/results/quality.json)).

## Searches

A is a chat over one book of 1,000 chunks, B over ten books of 1,000, C over ten books of 2,500. Each cell has runs a and b. PG is keyword search in Postgres (today), Qd is keyword search in Qdrant. Vector search is in Qdrant in both. Each case had 1,500 searches per run at 5 a second, with no errors.

| Chunks | Case | Keyword median ms: PG | Qd | Vector median ms beside Qd | Whole search p95 ms: PG | Qd | Searches a second that hold: PG | Qd |
|---|---|---|---|---|---|---|---|---|
| 200,000 | A | 12.0, 11.7 | 16.6, 16.5 | 14.8, 14.5 | 15.2, 15.7 | 19.2, 20.2 | 40, 113 | 80, 28 |
| 200,000 | B | 24.0, 23.9 | 60.6, 24.6 | 17.7, 18.4 | 42.9, 42.7 | 76.8, 77.5 | 40, 40 | 20, 40 |
| 200,000 | C | 22.9, 22.6 | 70.7, 23.9 | 36.3, 35.0 | 44.1, 43.1 | 82.7, 43.9 | 20, 28 | 14, 28 |
| 1,000,000 | A | 15.2, 13.9 | 19.9, 16.5 | 18.2, 15.6 | 40.7, 17.2 | 26.0, 37.7 | 80, 113 | 40, 80 |
| 1,000,000 | B | 95.1, 107.8 | 26.6, 21.0 | 22.6, 19.4 | 145.1, 160.3 | 65.9, 38.4 | 10, 10 | 40, 57 |
| 1,000,000 | C | 112.3, 125.5 | 126.5, 85.2 | 95.1, 75.3 | 157.0, 177.8 | 155.2, 102.7 | 5, 5 | 5, 5 |

A **rate that holds** is the highest number of searches a second with p95 at most 300 ms, in fixed steps of 30 s.

**Processor time per whole search,** both stores added, in ms:

| Chunks | Case | PG | Qd |
|---|---|---|---|
| 200,000 | A | 11, 11 | 10, 10 |
| 200,000 | B | 30, 30 | 53, 32 |
| 200,000 | C | 46, 44 | 87, 42 |
| 1,000,000 | A | 16, 14 | 14, 12 |
| 1,000,000 | B | 104, 117 | 37, 27 |
| 1,000,000 | C | 246, 266 | 397, 261 |

## Reported, not judged

| | 200,000 | 1,000,000 |
|---|---|---|
| First fill, minutes | 5.4, 5.3 | 31.9, 28.7 |
| Qdrant memory, highest up to the end of the fill, GB | 6.9, 7.0 | 11.7, 10.9 |
| Qdrant memory, highest after a restart, GB | 2.8, 2.8 | 7.3, 7.4 |
| Keyword index on disk, Postgres, GB | 0.31, 0.31 | 1.25, 1.25 |
| Keyword index on disk, Qdrant, GB | 0.35, 0.35 | 1.55, 1.63 |
| Parts (segments) of the collection after the fill and at the end | 2 and 5, 2 and 3 | 5 and 6, 6 and 7 |
| New book of 1,000 chunks found in Qdrant after, seconds (3 books) | 3.7 to 4.3, 3.9 to 4.1 | 3.9 to 3.9, 4.0 to 6.1 |

## Why case C fell from 10 to 5

Added 2026-12-30 ([#637](https://github.com/phuchaitt3/book-rag-app/issues/637)), from the saved results only, without a new run. The test before this one ([qdrant-ships.md](qdrant-ships.md)) held 10 searches a second in case C with the same design as the PG arm here. Both tests saved the same measures of search by meaning, on the same type of machine:

| Chunks | Case | Meaning, median ms: before | here, PG arm | Qdrant's processor time per search, ms: before | here, PG arm |
|---|---|---|---|---|---|
| 200,000 | B | 15.7, 17.9 | 17.4, 17.1 | 7.5, 8.3 | 8.0, 7.8 |
| 200,000 | C | 14.5, 16.6 | 35.4, 34.1 | 6.1, 6.9 | 26.7, 25.2 |
| 1,000,000 | B | 17.1, 17.8 | 17.8, 17.2 | 11.6, 13.1 | 12.6, 12.0 |
| 1,000,000 | C | 19.9, 20.1 | 66.5, 65.0 | 20.5, 20.8 | 143.2, 152.2 |

- **The drop is real, not chance.** Qdrant's work per case C search is about 4 times higher at 200,000 chunks and 7 times higher at 1 million, in both runs at both sizes.
- **It explains the lower rate.** Both stores share two processors. At 10 searches a second they needed about 1.1 processors before, and would need about 2.5 here, more than there are (calculated from the times at 5 a second).
- **It is only in searches that walk Qdrant's graph.** Case B compares every chunk of the chosen books and did not change, so the machine is not the cause.
- **Which change caused it is not settled.** Between the tests, three things changed together: Qdrant 1.20.0 to 1.21.0, its build, and the search words in the collection. The number of segments did not explain it: 5 before, 5 and 6 here at 1 million, and 2 in all four runs at 200,000.
- **Leading explanation, not tested:** by default Qdrant adds links to the graph for every common word of a text field, and the app does not turn that off. More links mean more comparisons per search. Slightly higher recall here (at 200,000: 0.996 against 0.992 and 0.991) fits a denser graph. If this is the cause, the app has the slowdown for chats over more than 20,000 chunks, because it uses the same settings.

The test that would settle it is planned in [PREREG-637.md](../../experiments/qdrant-graph-links/PREREG-637.md). The table comes from [saved.py](../../experiments/qdrant-graph-links/saved.py).

## How far to trust this

- **The test data has fewer different word pairs than the real book:** 22,172 in its first 392 chunks, against 48,160 in the book's 392. That flatters the memory of both searches. It also has fewer pairs in all (37,413 against 87,467).
- **The runs used the static musl build of Qdrant 1.21.0,** because the other build does not start on the test machine. The app ships the Docker image, which was not timed.
- **Time to add a book** covers the whole path (saved in Postgres, then copied to Qdrant with its words). It does not compare the two keyword searches.
- **The queries are passages, not user questions.** Stores and sender shared one machine, and both stores fit in memory.
- **Two runs per size** share the machine type and data, not the queries. The quality result is from one question book.
- 500,000 chunks was left out on purpose.

## Setup and rerun

Four Kaggle sessions, one per size and run, 69 to 118 min each (estimated: about 1 h at 200,000 and 2 to 2.5 h at 1 million): 4 processors (2 physical cores, Intel Xeon at 2.20 GHz), 33.7 GB of memory. Quality: laptop with a GTX 1660 Ti for the reranker, clock capped at 1350 MHz.

```
python scripts/kaggle_run.py build keyword-full-200k-a
python scripts/kaggle_run.py push keyword-full-200k-a
python scripts/kaggle_run.py wait keyword-full-200k-a
python experiments/qdrant-keyword/judge.py
```

The same for `200k-b`, `1m-a` and `1m-b`. The last command applies the rule. Raw results and the time of every judged search are in [experiments/qdrant-keyword/results](../../experiments/qdrant-keyword/results).
