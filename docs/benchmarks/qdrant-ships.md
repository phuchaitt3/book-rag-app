# The app's own Qdrant search at 200,000, 500,000 and 1 million chunks

Measured 2026-12-26 ([#561](https://github.com/phuchaitt3/book-rag-app/issues/561)). Question: may Qdrant become the default for vector search ([ADR 0020](../adr/0020-vector-search-in-qdrant.md))? The earlier comparison ([qdrant-compare.md](qdrant-compare.md)) used test code; this one runs the code that ships. Targets, cases and the rule were written before any run, in [PREREG-561.md](../../experiments/qdrant-ships/PREREG-561.md), and not changed after a full run was seen.

## Result

**Pass: every target is met at every size, in both runs, so Qdrant becomes the default.** No third run was needed.

- **Closest call:** p95 of 146 ms against the 300 ms allowed (1 million chunks, case B). The lowest mean recall is 0.991 against 0.95.
- **Both stores held the same chunks** after the first fill, after damage made on purpose and after Qdrant was killed in the middle of a write. The repair was always complete after one check.
- **The keyword search in Postgres now sets the pace,** as ADR 0020 expected. At 1 million chunks it takes 129 to 145 ms at p95 in cases B and C, Qdrant 21 to 26 ms.

## Searches

A is a chat over one book of 1,000 chunks, B over ten books of 1,000, C over ten books of 2,500. Two figures are runs a and b. Each case had 1,500 searches per run at 5 a second, with no errors.

| Size | Case | Recall | p95 ms | of which Qdrant part | of which keyword part | Rate | Rate in #491 |
|---|---|---|---|---|---|---|---|
| 200,000 | A | 1.0, 1.0 | 14, 15 | 13, 15 | 13, 13 | at least 160, at least 160 | 113, at least 113 |
| | B | 1.0, 1.0 | 40, 40 | 17, 20 | 40, 39 | 40, 40 | not comparable |
| | C | 0.992, 0.991 | 28, 30 | 16, 19 | 27, 29 | 57, 57 | 40, 57 |
| 500,000 | A | 1.0, 1.0 | 27, 38 | 27, 37 | 15, 36 | at least 113, at least 113 | 113, 40 |
| | B | 1.0, 1.0 | 71, 82 | 20, 19 | 71, 81 | 20, 20 | not comparable |
| | C | 0.996, 0.996 | 74, 89 | 25, 23 | 73, 88 | 20, 20 | 20, 20 |
| 1,000,000 | A | 1.0, 1.0 | 42, 43 | 42, 43 | 19, 23 | at least 113, 80 | 80, 113 |
| | B | 1.0, 1.0 | 139, 146 | 21, 23 | 138, 145 | 10, 10 | not comparable |
| | C | 0.999, 0.994 | 133, 130 | 24, 26 | 133, 129 | 10, 10 | 10, 10 |

- **Recall** is the share of the true 30 nearest chunks that the vector search returns. The two parts run at the same time, so the slower one decides. The Qdrant part includes loading the texts from Postgres.
- **Rate** is the highest number of searches a second with p95 at most 300 ms, in fixed steps of 30 s. One step up or down is within the spread between two runs. No case fell below #491, so there is no cause to look for.
- **B is not compared with #491,** because it is a different search now: up to 20,000 chunks the app has Qdrant compare every chunk, which gives the recall of 1.0.
- **The worst single searches** in C had a recall of 0.87 and 0.87 (200,000), 0.90 and 0.93 (500,000), and 0.93 and 0.70 (1 million).
- **Above the highest rate that held, searches get too slow, and in 7 of the 18 cases some fail.** At one step more, up to 1,061 of a step's 2,400 searches ended in an error. In runs 200k-b and 500k-b Qdrant logged timeouts at those moments. The stores' processors were then about 98% busy, so plain overload is the likely cause; it was not tested. No judged search failed.

## The check that keeps Qdrant in step

It ran once in the middle of each judged measurement, so its cost is inside the figures above.

| | 200,000 | 500,000 | 1,000,000 |
|---|---|---|---|
| Nothing to repair, as logged | 0.1 s | 0.1 to 0.2 s | 0.2 to 0.3 s |
| The same with the start of the program | 2.4 to 4.0 s | 2.9 to 4.3 s | 3.0 to 4.3 s |
| Repair of 1,334 missing and 1,000 left-over chunks | 0.9, 1.1 s | 1.2, 1.1 s | 1.2, 1.2 s |
| Repair of 500 chunks lost in the crash | 0.4, 0.5 s | 0.7, 0.5 s | 0.6, 0.7 s |
| First fill of an empty Qdrant | 3.5, 4.0 min | 12, 10 min | 22, 24 min |

**It stays at every 5 minutes.** The rule keeps that up to 5 s for a check with nothing to repair, at 1 million chunks. The median was 0.2 s.

**Jobs per worker: the rule says 4, but 2 is what the figures support.**

- The check needs up to 195 MiB of its own while it fills Qdrant. The rule says 4 jobs instead of 5 above 162 MiB.
- The rule left something out: the job that copies a book needs memory for that too. Its process grew by up to 66 MiB (from 15 to 81). The memory per job that the rule builds on was measured without this copy.
- With both added, 4 jobs could need up to about 900 MiB, 3 about 750 and 2 about 610, of the 691 allowed in a worker of 768 MB (calculated, and an upper bound: a job may reuse memory from reading the PDF). So [worker-concurrency.md](../operations/worker-concurrency.md) says 2 until a whole worker is measured ([#559](https://github.com/phuchaitt3/book-rag-app/issues/559)). This departs from the rule on the safe side, was decided after seeing the figures and does not touch the pass. The default of 1 job is not affected.

## Reported, not judged

| | 200,000 | 500,000 | 1,000,000 |
|---|---|---|---|
| One book of 100,000 chunks: mean recall | 0.965, 0.972 | 0.966, 0.966 | 0.980, 0.982 |
| One book of 100,000 chunks: worst search | 0.23, 0.67 | 0.73, 0.57 | 0.77, 0.80 |
| One book of 100,000 chunks: p95 (200 searches) | 16, 22 ms | **788**, 19 ms | **553**, 30 ms |
| New book of 1,000 chunks found after (3 books) | 2.8 to 3.5 s | 2.9 to 3.7 s | 2.9 to 7.9 s |
| Qdrant on disk, vectors included | 0.9 GB | 2.2 GB | 4.4 GB |

**The large book was slow in two of six runs** (788 and 553 ms). The cause was not found. The median was 33 and 26 ms, so a small share of slow searches makes the difference. The other run of the same size had 19 and 30 ms.

## How far to trust this

- **The queries are passages, not user questions,** which is easier for a vector index.
- **Both stores fit in memory,** on one machine that also sent the searches. A small server would read more from disk.
- **Postgres ran with safe-write settings off,** so an added book and the first fill can take longer in a real setup.
- **Books had 1,000 chunks or more, real ones about 400.** Up to 20,000 chosen chunks the size of the books does not matter, because every chunk is compared. Just above that, a chat over very many small books can miss chunks: with books of 100 chunks, trials gave a recall of 0.91 at 20,000 chosen chunks and 0.96 at 40,000 ([trial](../../experiments/qdrant-ships/PREREG-561.md#the-limit-a-second-shorter-trial)).
- **The 20,000 limit was chosen after trials,** by a departure from the trial's own rule that the plan describes. The full runs then judged it with targets fixed before.
- **Two runs per size,** which share the machine type and the data but not the queries.

## Setup and rerun

Six Kaggle sessions, one per size and run, 39 to 75 min each: 4 processors at 2.20 GHz (Intel Xeon), 33.7 GB of memory, the same processor model as #491. Postgres 17.12 without its vector index, Qdrant 1.20.0, app code of commit `f0b8df3`.

```
python scripts/kaggle_run.py build ships-full-200k-a
python scripts/kaggle_run.py push ships-full-200k-a
python scripts/kaggle_run.py wait ships-full-200k-a
python experiments/qdrant-ships/judge.py
```

The same for `200k-b`, `500k-a`, `500k-b`, `1m-a` and `1m-b`. The last command applies the rule and prints the tables. Raw results and the time of every judged search are in [experiments/qdrant-ships/results](../../experiments/qdrant-ships/results).
