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
- **Where it is not:** ten books of 2,500 chunks (case C). Both searches hold only 5 a second, and Qdrant's processor time per search is as high as Postgres' or higher. Part of the cost of search by meaning here comes from a Qdrant setting the app can turn off: [below](#why-case-c-fell-from-10-to-5).
- **Case A** misses by 0.9 and 1.7 ms. The verdict does not rest on it: case C misses both its limits clearly.
- **At 200,000 chunks,** which limits 1 to 3 do not judge, Qdrant's keyword part is slower than Postgres' in most cells. The two runs differ a lot in cases B and C (61 and 25 ms, 71 and 24 ms), so those figures are weak. The spread follows from which books were chosen and where Qdrant stored them ([evidence and the test planned for it](../../experiments/qdrant-keyword/PREREG-645.md#what-the-saved-runs-already-show), 2026-12-30).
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

Added 2026-12-30 ([#637](https://github.com/phuchaitt3/book-rag-app/issues/637)).

**Cause, tested in one session at 200,000 chunks: extra graph links for words.** By default Qdrant adds links to its search graph for every common word of a text field. The app never filters search by meaning on a word, so it pays for these links and does not use them. The slowdown was in chats over more than 20,000 chunks. New collections have the links off since [#642](https://github.com/phuchaitt3/book-rag-app/issues/642); one made before needs a [rebuild](../operations/runbook.md).

**At 1 million chunks the fix is measured for keyword search only.** In the image the app ships, with the links off, a case C keyword search needs about **19 ms** of processor time (one Kaggle session, 2026-12-30, three turns of 200 searches: 18.5, 19.2, 19.2). The runs behind this page gave 249 and 104 ms, calculated and with the links on; why they were so high is not known. With about 21 ms for search by meaning (calculated), a whole search would need about 40 ms, under the 100 that 20 searches a second allow on two processors.

- **One finished part, not the app's several.** The app kept 5 to 7 parts at this size. On the laptop four parts cost about 1.4 times as much as one; even at 1.5 times, keyword search would need about 29 ms (calculated).
- **Not measured with the links off:** the rate of searches that holds, and the answers found. Every other 1 million figure on this page, the 5 searches a second in case C included, is from the static build with the links on.

[Plan, rule and result](../../experiments/qdrant-keyword/PREREG-645.md#result-at-1-million-chunks-2026-12-30).

### What the saved runs showed

The test before this one ([qdrant-ships.md](qdrant-ships.md)) held 10 searches a second in case C with the same design as the PG arm here. Both tests saved the same measures of search by meaning, on the same type of machine:

| Chunks | Case | Meaning, median ms: before | here, PG arm | Qdrant's processor time per search, ms: before | here, PG arm |
|---|---|---|---|---|---|
| 200,000 | B | 15.7, 17.9 | 17.4, 17.1 | 7.5, 8.3 | 8.0, 7.8 |
| 200,000 | C | 14.5, 16.6 | 35.4, 34.1 | 6.1, 6.9 | 26.7, 25.2 |
| 1,000,000 | B | 17.1, 17.8 | 17.8, 17.2 | 11.6, 13.1 | 12.6, 12.0 |
| 1,000,000 | C | 19.9, 20.1 | 66.5, 65.0 | 20.5, 20.8 | 143.2, 152.2 |

- **The drop is real, not chance.** Qdrant's work per case C search is about 4 times higher at 200,000 chunks and 7 times higher at 1 million, in both runs at both sizes.
- **It explains the lower rate.** Both stores share two processors. At 10 searches a second they needed about 1.1 processors before, and would need about 2.5 here, more than there are (calculated from the times at 5 a second).
- **It is only in searches that walk Qdrant's graph.** Case B compares every chunk of the chosen books and did not change, so the machine is not the cause.
- **They could not say which change caused it.** Between the tests, three things changed together: Qdrant 1.20.0 to 1.21.0, its build, and the search words in the collection. The number of segments did not explain it: 5 before, 5 and 6 here at 1 million, and 2 in all four runs at 200,000.

The table comes from [saved.py](../../experiments/qdrant-graph-links/saved.py).

### The run that separates the changes

Four setups with the same 200,000 chunks, books and queries, on one Kaggle CPU machine, one Qdrant running at a time. Each had 500 searches by meaning per case at 5 a second, in two turns with different queries and the order of the setups reversed; no errors. The rule was written before the run and not changed after it ([PREREG-637.md](../../experiments/qdrant-graph-links/PREREG-637.md)). Each cell has turns 1 and 2, case C:

| Setup | Qdrant's processor time per search, ms | Times setup 1 | By the rule | Median ms | Recall@30 |
|---|---|---|---|---|---|
| 1. Qdrant 1.20.0, no words | 6.8, 5.4 | 1 | | 9.4, 9.2 | 0.991, 0.988 |
| 2. Qdrant 1.21.0 (static build), no words | 6.1, 5.9 | 0.89, 1.08 | not slow | 9.9, 9.7 | 0.993, 0.988 |
| 3. As 2, with words and their links (as the app) | 18.7, 18.4 | 2.76, 3.38 | **slow** | 22.2, 21.7 | 0.998, 0.995 |
| 4. As 3, links off | 6.2, 6.2 | 0.91, 1.14 | not slow | 10.0, 10.1 | 0.994, 0.991 |

Slow is at least 2 times setup 1, not slow at most 1.4 times.

- **Both turns name the same cause.** The new version and build alone are not slow, and neither are the words without their links. Only the links make the difference.
- **The test is valid by its own checks.** Case B, which does not use the graph, differs by at most 1.14 times between setups (limit 1.4), and every vector was indexed in all four.
- **Turning the links off keeps recall above the 0.95 limit,** with slightly fewer of the right chunks found than with them (0.994 and 0.991 against 0.998 and 0.995).
- **Filling is slower with the links too:** 524 s with them, 316 s without, and 118 and 114 s for the setups without words (one fill each, not judged).

Limits of this run:

- **One session.** Both turns share one machine and one build of each graph, which is weaker evidence than two sessions.
- **200,000 chunks only.** The slowdown was 7 times at 1 million in the saved runs, and was not taken apart there.
- **Search by meaning only.** Keyword search now runs in Qdrant too; its cost in case C was not timed here.
- **One unexplained slow stretch.** In setup 1, turn 1, 37 searches took over 20 ms, all between search 422 and 458 of 500, so its p95 was 33 ms against 10 ms in turn 2. The rule does not read p95. If the stretch also raised setup 1's processor time, setup 3 looks less slow in turn 1 than it is, not more.
- The Docker image the app ships was not timed in these runs (later tests: next section); setup 3 creates its collection with the app's own code.

Figures: [ratios.json](../../experiments/qdrant-graph-links/results/ratios.json), all results in [the same folder](../../experiments/qdrant-graph-links/results). The session took 61 min.

## How far to trust this

- **The test data has fewer different word pairs than the real book:** 22,172 in its first 392 chunks, against 48,160 in the book's 392. That flatters the memory of both searches. It also has fewer pairs in all (37,413 against 87,467).
- **The runs used the static musl build of Qdrant 1.21.0,** because the other build does not start on the test machine. The app ships the Docker image, which was not timed in these runs. Tests of both builds on free GitHub machines (2026-12-30, 200,000 chunks, 200 searches per turn, three turns) put case C keyword search at 1.5 to 8 ms of processor time in the image and 1.7 to 18 in the static build, against 56 calculated from run a. The machine made the largest difference: the same static program and searches cost 17.7 ms on one processor and 1.7 on another. **So read the keyword times in cases B and C as figures of this build on this machine, probably too high for the app.** On a Kaggle machine with the same processor name (one session, 2026-12-30, three turns of 200 searches), the image needs about 7 ms and the static build about 10, so the 56 did not come back; why run a was so high is not known. ([result](../../experiments/qdrant-keyword/PREREG-645.md#result-on-kaggle-2026-12-30)). At 1 million chunks the image needs about 19 ms in one finished part ([above](#why-case-c-fell-from-10-to-5)).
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
