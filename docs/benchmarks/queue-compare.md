# The upload queue: Postgres against Redis

Measured 2026-12-24 ([#419](https://github.com/phuchaitt3/book-rag-app/issues/419)). The decision it led to is [ADR 0014](../adr/0014-ingestion-queue-in-redis.md). Limits and steps were written before the runs, in [PREREG-419.md](../../experiments/queue-compare/PREREG-419.md); the two follow-ups were planned after the main run had been seen, each before its own first run.

## Result

| | Rate held in 3 of 3 (jobs/s) | 1. At least 100 jobs/s | 2. Search not slowed at 100 jobs/s | 3. 100 jobs/s with 500,000 finished jobs |
|---|---|---|---|---|
| Postgres, as the app has it | 50 | **missed** | **missed** | met |
| Postgres, commits do not wait for the disk | 200 | met | **missed** | met |
| Separate Postgres server for the queue | none tested (50 missed twice) | **missed** | not judged | **missed** |
| Separate server, commits do not wait for the disk | 100 | met | met | met |
| Redis | 400 | met | the reference | not tested |

- **Redis holds the highest rate.** Its limit was not found: at 800 it held 2 of 3 with the test driver at 1.7 to 2.0 of its 2 processors, so the driver was probably the limit.
- **Postgres could have stayed.** A second server whose commits do not wait for the disk meets all three limits.
- **The planned load is far below every limit:** about 0.1 jobs per second on average, for thousands of uploads per day (an estimate).
- **The search limit is weak evidence.** It moved between runs as much as between queues ("How far to trust this").

## Why Postgres stalls

Each new job sends a `NOTIFY` to wake the workers, and Postgres lets only one transaction with a `NOTIFY` commit at a time. Each job therefore waits for the flush to disk of the job before it. The database log shows it on both servers: the slow statements in the stalls are nearly all `COMMIT`, the longest 2.0 s on the separate server, and the lock waited for is the one `NOTIFY` takes.

This is why a separate server alone does not help: the queue still waits for the same disk. With `synchronous_commit = off` a commit does not wait. The price is that a power cut can lose the last moments of queue changes (under about a second), close to what Redis accepts here, which saves once per second.

## Setup

- **Machine:** PC with an Intel Core i3-8100 (4 cores) and 16 GB, Docker with 4 processors and 7.7 GB. Graphics card not used.
- **Containers:** each Postgres 1 processor and 1 GB; Redis 1 processor and 1 GB; the driver (producer, two workers of 20 jobs each, search probe) 2 processors and 2 GB. All share one disk.
- **To repeat it,** check out commit `fe797c0`, the last one with the Postgres queue: the app no longer installs the packages compared here.
- **Queues:** Procrastinate 3.10.0, as the app shipped it then, and Taskiq 0.13.0 with taskiq-redis 1.2.4 streams on Redis 8.
- **Load:** 30 s per rate, three repeats, the order reversed in repeat 2. A job waits 10 ms, so the queue is the limit. A queue keeps up when p95 of the wait is at most 1 s and the last job starts within 5 s. After a miss, higher rates are skipped in that repeat.
- **Search probe:** the app's search, 5 times per second over 20,000 made-up chunks. It shows a change, not a realistic search time.
- Commands: `python run.py <part>`; raw lines, hardware included, are in [results/](../../experiments/queue-compare/results).

## All steps

p95 of the wait in seconds, repeats 1 / 2 / 3. Bold: did not keep up. "–": skipped after a miss.

**Main run**

| Jobs/s | Postgres, as the app has it | Redis |
|---|---|---|
| 10 | 0.03 / 0.06 / 0.03 | 0.01 / 0.01 / 0.01 |
| 50 | 0.63 / 0.89 / 0.03 | 0.00 / 0.01 / 0.00 |
| 100 | **1.31** / 0.86 / **8.05** | 0.00 / 0.00 / 0.00 |
| 200 | – / **5.04** / – | 0.02 / 0.00 / 0.00 |
| 400 | – | 0.00 / 0.03 / 0.00 |
| 800 | – | 0.37 / **1.16** / 0.01 |
| 1,600 | – | **1.39** / – / **5.32** |
| 100, with 500,000 finished jobs | 0.06 / 0.05 / 0.03 | not tested |

**Follow-up 1: commits do not wait for the disk (same server)**

| Jobs/s | With the setting | As the app has it | Redis |
|---|---|---|---|
| 10 | 0.02 / 0.02 / 0.02 | | |
| 50 | 0.02 / 0.02 / 0.02 | | |
| 100 | 0.26 / 0.02 / 0.02 | 0.03 / 0.03 / 0.03 | 0.00 / 0.00 / 0.00 |
| 200 | 0.02 / 0.02 / 0.12 | | |
| 400 | 0.67 / **2.51** / **21.33** | | |
| 800 | **27.83** / – / – | | |
| 100, with 500,000 finished jobs | 0.02 / 0.02 / 0.02 | | |

**Follow-up 2: a separate server for the queue**

| Jobs/s | As it comes | With the setting | As the app has it | Redis |
|---|---|---|---|---|
| 50 | 0.03 / **2.92** / **1.18** | 0.02 / 0.02 / 0.01 | | |
| 100 | 0.02 / – / – | 0.02 / 0.02 / 0.02 | 0.04 / 0.12 / 0.07 | 0.00 / 0.01 / 0.00 |
| 200 | 0.08 / – / – | **1.17** / 0.02 / 0.65 | | |
| 400 | **14.64** / – / – | – / 0.63 / **3.83** | | |
| 800 | – | – / **25.90** / – | | |
| 100, with 500,000 finished jobs | 0.12 / 0.14 / **1.10** | 0.02 / 0.02 / 0.02 | | |

The prediction written before follow-up 2 held for the setting. For the server as it comes, the missed rate was predicted; its effect on search could not be judged, because it reached 100 jobs per second in one repeat only.

**Search at 100 jobs per second**, p95 in milliseconds (median of three repeats):

| Run | Queue | Redis | Allowed | Outcome |
|---|---|---|---|---|
| Main | 71.8, as the app has it | 56.9 | 68.3 | missed |
| Follow-up 1 | 60.7, with the setting | 33.4 | 43.4 | missed |
| Follow-up 1 | 50.4, as the app has it (control) | 33.4 | 43.4 | over |
| Follow-up 2 | 55.2, separate server with the setting | 56.5 | 67.8 | met |
| Follow-up 2 | 56.8, as the app has it (control) | 56.5 | 67.8 | within |

## Failure cases

| Case | Postgres | Redis |
|---|---|---|
| Queue server killed, about 1,020 confirmed jobs | 0 lost | 0 lost |
| Two jobs for one book, 50 pairs | 0 overlap | 50 overlap; 0 with a lock of our own |
| Job longer than the re-delivery time (15 s against 5 s; default 10 minutes) | runs once | with new jobs arriving: runs 3 times in 60 s, also with our lock; quiet queue: once |
| Worker killed, 20 jobs running and 180 waiting | the 180 run; the 20 stay stuck. With the library's recovery step, all run after about 32 s | with new jobs arriving: all start, the last after 611 s; quiet queue: 100 of 200 unfinished after 780 s |

- The stuck Postgres jobs are a missing call in the app ([#503](https://github.com/phuchaitt3/book-rag-app/issues/503)), not a limit of the queue.
- The Redis failures are the work of the move ([#502](https://github.com/phuchaitt3/book-rag-app/issues/502)).
- The failure cases were not repeated on the separate server: the library is the same.

## How far to trust this

- **Postgres at 100 jobs per second is at its edge, not clearly below it.** As the app has it, it missed 2 of 3 steps in the main run and held all 6 control steps of the follow-ups. The disk's flush speed differs between runs.
- **The search figures are noisy.** Each p95 rests on 150 searches, and Redis alone moved from 56.9 to 33.4 and back to 56.5 ms. In follow-up 2 the app's present setup would have met the search limit. Compare only within a run.
- **Repeat 3 of the main run was run again as a whole**, because another program had used the disk and a processor. This was decided after seeing the results. With the first repeat 3 instead, Postgres still misses limit 1 and also misses limit 3.
- **Steps rejected because the PC was busy:** three in the main run and its first repeat 3, one in each follow-up, all Postgres. Counting them instead of their retakes changes one figure: Postgres as the app has it holds 10 instead of 50. No limit changes its outcome in the main run or the follow-ups.
- One machine, one disk and jobs that do nothing. A faster disk would raise every Postgres figure that waits for it.
- Not measured: the library without `NOTIFY` (workers asking at intervals), and Redis with 500,000 finished jobs.
