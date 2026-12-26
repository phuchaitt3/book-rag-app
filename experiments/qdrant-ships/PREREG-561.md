# Pre-registration: does the app's own Qdrant search meet the targets? (#561)

Written 2026-12-26, before any run of this test and before its code. Smoke runs only look for bugs and give the expected run time; nothing from them is a result. A target, case or rule changed after a full run has been seen makes the affected result exploratory, and the result page says so.

Plan: Opus 5.6, 2026-12-26, not checked by anyone else.

## Question

May Qdrant become the default ([ADR 0020](../../docs/adr/0020-vector-search-in-qdrant.md))? The comparison of [#491](../qdrant-compare/PREREG-491.md) answered for test code. This test answers for the code that ships: the app's search, its copy from Postgres and its check, with the package versions of the lockfile.

## Setup

- **As in #491:** data, books, held-back queries, cases, 30 results per search, target limits, rate steps, processors, Postgres and Qdrant versions, machine type (Kaggle, 4 virtual processors, about 32 GB). The measuring code is imported, not copied.
- **Different from #491:** Qdrant only, and Postgres without its vector index, as after the switch. The search effort is the app's fixed 256 at every size, not chosen per size. Qdrant is filled by the app's check program from an empty start, not by the test. Every book has a finished job, as in the app.
- **Six runs, side by side:** 200,000, 500,000 and 1,000,000 chunks, each with query seeds 418 (a) and 419 (b). Sizes are not compared with each other.
- **The check runs once in the middle of each judged measurement** (300 s), because the app starts one every 300 s. Its cost to searches is therefore inside the judged figures. No check runs during the rate steps.

## Targets

For each of the cases A (one book of 1,000 chunks), B (ten of 1,000) and C (ten of 2,500), at each size:

1. mean recall@30 against an exact scan at least 0.95,
2. p95 of the whole search (vectors and keywords together) at most 300 ms at 5 searches a second, 1,500 searches,
3. no errors.

And at each size, compared id by id by code that is not the app's:

4. Postgres and Qdrant hold the same chunks after the first fill, after a check that had to repair damage made on purpose (a book gone, some chunks of a book gone, a book that Postgres does not have), and after Qdrant was killed in the middle of a book's copy and one check ran.

Targets 1 to 3 are those of #491; their reasons are there. Target 4 replaces its "after the repairs, both stores hold exactly the same ids".

## Rule

- **Pass:** every target is met at every size in both runs. The switch goes on.
- **Fail:** the same target is missed, in the same case and size, in both runs. Postgres stays the default, and the owner gets the figures.
- **The runs disagree:** that size is run a third time with seed 420, after asking the owner because it takes over 30 minutes. A target then counts as met when two of the three runs meet it.
- A run that stopped early is repeated and does not count.

## The check: settled here, does not decide the switch

- **How often it runs.** Judged is the time of a pass with nothing to repair at 1,000,000 chunks, as the program logs it: the median of 5 passes, and the higher of the two runs. Up to 5 s, the interval stays 5 minutes. Over 5 s, the interval becomes 60 times that time, rounded up to whole 5 minutes, so that a check never takes more than 1/60 of the time. The 1/60 is the agents' judgement, no published value was looked for.
- **How many jobs a worker may run.** [worker-concurrency.md](../../docs/operations/worker-concurrency.md) allows 5 with 768 MB, calculated from 97 MiB for a check that has copied nothing. The highest memory of the check's own, also while it fills Qdrant, replaces that figure. Five jobs take about 529 MiB (between the measured 440 for 4 and 618 for 6) of the 691 MiB allowed, so above 162 MiB the page says 4.

## Reported, not judged

- The time of the two halves of a check, Qdrant's count and the Postgres query, separately; the time of a check while searches run.
- The time and memory of the first fill, which is also the move to Qdrant and the repair after a lost disk.
- The highest rate per case, as in #491. If it is more than two steps below the lower of the two runs of #491, in both runs, the cause is found before the switch. One step is within the spread between two runs.
- Case D (one book of 100,000 chunks); the time until an added book of 1,000 chunks is found.
- The memory of its own that a job process needs for the copy, in a process started the way the worker starts it.
- If Kaggle gives another processor model than in #491 (Intel Xeon, 2.20 GHz), the targets still count, because they are absolute; the rates are then not compared.

## Limits known in advance

- Those of #491: passages as queries, sender and stores on one machine, both stores fit in memory, Postgres with safe-write settings off.
- About 1,000 chunks per book. Real books have about 400, so the same number of chunks means more books, which the check counts one by one.
- The heaviest step has no trial of its own at 1,000,000 chunks. #491 ran the same searches at that size, with about 20 GB of memory to spare; the check program is new there.

## Added after the trial runs, before any full run

2026-12-26, after the trials with 2,000 and 20,000 chunks (Kaggle, 4 processors at 2.20 GHz). No target, case or part of the rule changed.

1. **The crash is repeated with an earlier kill until chunks are missing** (5 ms after the start of the write, then 1 ms, then at once). In the trials a write of 10 and of 100 vectors was saved within 5 ms, so there was nothing to repair. #491 lost its 500 vectors at 5 ms in both runs, so the full runs should need one try. A run in which no try leaves a chunk missing does not count, because it did not test the repair.
2. **What the judge refuses, as code** (`judge.py`): a run that is not complete or used other values than planned, a check with nothing to repair that failed or put something right, and one that started outside the judged searches.
3. **A limit that these runs cannot show: searches over several small books.** In the 20,000-chunk trial, case B (ten books, there of 100 chunks) had a mean recall of 0.69 over 100 searches; A and C had 0.996 or more. The suspected cause, not tested: Qdrant gives a book links of its own only where one segment holds 125 of its vectors ([PREREG-491.md](../qdrant-compare/PREREG-491.md), item 9), and only a search in one such book is compared vector by vector. The full runs have books of 1,000 chunks and more, so a pass says nothing about smaller ones, and real books of about 400 chunks, split over several segments, may be affected.

## Small books: a trial that chooses the setting, before any full run

Written 2026-12-26, before the trial. Plan: Opus 5.6, 2026-12-26, not checked by anyone else; the owner chose to make the trial. Nothing from it is a result.

- **Run:** `qdrant-small` in `scripts/kaggle_kernels/qdrant_compare.toml`: about 500,000 chunks, books of 400, the tuning queries only, 100 searches per case, the app's search effort of 256. A is one book of 400, B ten of 400, C ten of 1,000, and T ten of 100. T shows where a setting fails next: the more segments a collection has, the fewer chunks of a book are in each, so T also stands for books of 400 in a larger collection. M is 100 books of 400 and D the one big book, 40,000 chunks each.
- **Tried:** links for a book from 500 KB (125 vectors in a segment, what the app has), 100 KB (25) and 10 KB (2), each with and without `acorn`. The exact comparison of every chunk of the chosen books is timed next to them.
- **Choice.** If a graph setting has a mean recall of at least 0.95 in all six cases, the one with the least Qdrant processor time per search, averaged over them. Otherwise the app compares every chunk of the chosen books when they hold few chunks together, and uses the graph above that:
  - A case goes to the exact comparison when no graph setting reaches 0.95 in it, or when the exact comparison needs no more processor time than the cheapest one that does. The limit is the number of chunks of the largest such case, as long as every smaller case goes there too.
  - The graph setting is the cheapest one that reaches 0.95 in every case above the limit; if no case is left above it, the setting stays as it is.
- **Changed after the 18,000-chunk smoke run, before the trial:** cases M and D, and the choice above. There, no limit repaired ten books of 40 or of 10 chunks (recall 0.89 and 0.18 at 10 KB), and the exact comparison found everything for less processor time than the graph. The first version of the choice had the exact comparison only as the way out for T, without a measured limit.
- **Cause:** the run also counts Qdrant's search path (graph, or vector by vector). The suspicion in item 3 above holds if B goes through the graph at 500 KB and a lower limit repairs its recall.
- The chosen setting then has to meet the targets above in the full runs, like everything else in the app.

### What the trial showed, and a departure from the choice above

2026-12-26, `qdrant-small` version 1, Kaggle, 4 processors at 2.20 GHz, 500,000 chunks in 4 segments, 973 s. Mean recall and Qdrant's processor time per search (ms), 100 searches each:

| Setting | A: 1 × 400 | B: 10 × 400 | C: 10 × 1,000 | T: 10 × 100 | M: 100 × 400 | D: 1 × 40,000 | Mean time |
|---|---|---|---|---|---|---|---|
| **500 KB, plain** (the app) | 1.000, 2.6 | 0.965, 8.8 | 0.997, 4.6 | **0.174**, 8.2 | 0.971, 12.2 | 1.000, 2.6 | 6.5 |
| 100 KB, plain | 1.000, 2.3 | **0.939**, 8.1 | 0.999, 8.4 | **0.704**, 2.9 | 0.976, 11.8 | 1.000, 6.8 | 6.7 |
| 10 KB, plain | 1.000, 2.3 | **0.890**, 7.0 | 0.999, 8.4 | **0.923**, 2.7 | 0.969, 10.8 | 1.000, 6.3 | 6.2 |
| 500 KB, `acorn` | 1.000, 14.0 | 1.000, 56.7 | 0.999, 17.3 | **0.544**, 19.4 | 0.998, 54.5 | 1.000, 11.2 | 28.9 |
| 100 KB, `acorn` | 1.000, 14.0 | 0.994, 53.4 | 1.000, 43.1 | 0.982, 16.7 | 0.999, 51.9 | 1.000, 33.3 | 35.4 |
| 10 KB, `acorn` | 1.000, 15.3 | 1.000, 45.5 | 0.999, 44.9 | 0.984, 11.2 | 0.998, 51.0 | 1.000, 37.1 | 34.2 |
| every chunk compared (at 500 KB) | 1.000, 1.3 | 1.000, 3.9 | 1.000, 6.3 | 1.000, 1.9 | 1.000, 28.6 | 1.000, 20.5 | 10.4 |

- **Cause:** half confirmed. B and T do go through the graph at 500 KB, and links for smaller books help T. They do not repair B, which gets worse. A mean hides searches that found nothing: at 500 KB the worst search in B, T and M had a recall of 0.
- **The choice as written picks 10 KB with `acorn`**, because two `acorn` settings reach 0.95 in all six cases. **It is not followed.** It needs about 12 times the processor time of the exact comparison in B and 6 times in T, and in the 18,000-chunk smoke run the same setting had a recall of 0.74 in T. The rule compared graph settings only with each other when one of them passed; that was a mistake in the rule. Taken instead is its second branch: compare every chunk up to a limit, the graph above it. Decided by Opus 5.6 after seeing the figures, not checked by anyone else. The full runs judge the outcome with targets fixed before.
- By that branch the graph setting stays at 500 KB without `acorn`, the cheapest in C, M and D, and the limit would be 4,000 chunks (B). But 4,000 leaves a gap that nothing here measured: many books of 100, a little above the limit.

### The limit: a second, shorter trial

Written before it runs. `qdrant-limit`: the same 500,000 chunks at 500 KB without `acorn`, selections of 4,000, 10,000, 20,000 and 40,000 chunks in books of 100 (T40 to T400), and of 10,000, 20,000 and 40,000 in books of 400 (M25 to M100).

- **Choice:** the smallest of 4,000, 10,000, 20,000 and 40,000 chunks above which every measured selection reaches a mean recall of 0.95 through the graph. If the 40,000 chunks in books of 100 miss it too, the limit is 40,000, and larger selections of such small books are a stated limit. Recall goes before processor time here: at 40,000 chunks the exact comparison needs 20 to 29 ms, against 3 to 12 for the graph, and stays below `acorn`.
- The run also times how the app learns the number of chunks: Qdrant's estimate from its index on the book id.

**Result at 500,000 chunks** (2026-12-26, `qdrant-limit` version 1, same machine type, 4 segments, 379 s). Mean recall through the graph, and Qdrant's processor time per search (ms), graph against exact:

| Chunks chosen | Books of 100 | Books of 400 |
|---|---|---|
| 4,000 | **0.468**, 5.5 / 3.9 | 0.965, 8.8 / 3.9 (first trial) |
| 10,000 | **0.873**, 6.0 / 7.6 | **0.935**, 10.5 / 8.2 |
| 20,000 | **0.934**, 6.4 / 13.5 | **0.9497**, 11.4 / 14.6 |
| 40,000 | 0.979, 7.4 / 25.0 | 0.977, 12.1 / 27.4 |

So the limit is **20,000 chunks**. Asking Qdrant for the number of chunks takes 1.4 to 3.6 ms and 0.5 to 1.2 ms of its processor time. Its estimate is up to 17% too low for many books, so a few searches just above the limit are compared exactly too, which costs time and no recall.

**The same at 1,000,000 chunks**, `qdrant-limit-1m`, written before it runs: a larger collection has more segments, and a limit that fails there would mean repeating the full runs. Same rule. The limit is the higher of the two. M200 (80,000 chunks) and D are reported, to show what lies beyond.

**Result at 1,000,000 chunks** (2026-12-26, version 1, same machine type, 7 segments, 662 s), same columns:

| Chunks chosen | Books of 100 | Books of 400 | One book |
|---|---|---|---|
| 4,000 | **0.416**, 7.0 / 4.0 | not run | |
| 10,000 | **0.709**, 7.6 / 7.6 | **0.947**, 19.3 / 9.9 | |
| 20,000 | **0.913**, 8.5 / 13.3 | 0.958, 22.2 / 18.1 | |
| 40,000 | 0.956, 9.7 / 25.3 | 0.981, 24.9 / 35.3 | 1.000, 2.9 / 22.5 |
| 80,000 | not run | 0.981, 27.5 / 67.8 | |

**The limit stays 20,000 chunks** (`EXACT_CHUNKS` in the app's `vector_index.py`; the graph setting stays at 500 KB without `acorn`). These are figures from one run each on tuning queries, not results.

**What this means for the full runs**, fixed before any of them:

- Cases, targets and the rule stay as they are, and **no case with small books is added**. Up to 20,000 chunks the app compares every chunk, so the size of the books no longer matters there; A (1,000 chunks) and B (10,000) test that path. C (25,000) and D (100,000) test the graph.
- B is no longer the same search as in #491, so its highest rate is reported but not compared with #491. For A and C the comparison stays.
- **Limits that stay:** just above 20,000 chunks in very small books the graph may miss the target (books of 100: 0.913 at 20,000 and 0.956 at 40,000, nothing measured between). Even where the mean passes, single searches can find nothing: the worst search over 40,000 chunks in books of 100 had a recall of 0. Item 3 of "Added after the trial runs" is settled by this section.

## Stop

A run stops and keeps its results after 5 hours, under 2 GB of available memory or under 5 GB of free disk.
