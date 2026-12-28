# Pre-registration: the shipped queue, and what one job process costs (#502)

Written 2026-12-25, before any measured run. Short trial runs only look for bugs and are never reported. A limit, step or rule changed after a measured run has been seen makes the affected result exploratory, and the result page says so.

Plan: Opus 5.6, 2026-12-25, not checked by anyone else.

## Part 1: does the shipped queue hold the rate it was chosen for?

[#419](PREREG-419.md) compared two queue libraries. The app now runs on neither: it uses Celery, writes a job row before each message, takes a lease per book and repairs the queue every 15 s ([ADR 0019](../../docs/adr/0019-celery-and-the-job-row-decides.md)). Each of these costs time that #419 did not measure.

**What runs.** The app's own code on both sides: `enqueue_ingestion` sends, the worker of `book_rag_worker.worker` receives, with its lease, its status changes in Postgres and its repair loop. Only the work on the book is replaced, by a wait of 10 ms as in #419, so that the queue is the limit. A real book adds seconds of work and a few more writes.

**Setup.** One GitHub-hosted runner (4 processors) for the whole part. Two workers with 8 jobs each and 1 processor each, as in the load test (8 is the most the app's documentation covers); Postgres 1 processor and 1 GB, Redis 1 processor and 1 GB, as in #419; two sending processes in a container with 2 processors.

**Load.** 10, 50, 100, 200 and 400 jobs per second, 30 s each, three repeats. Sent at fixed times whether or not earlier jobs have finished; the wait counts from the planned send to the moment the job row says `running`. A queue **keeps up** as in #419: every job sent and started, p95 of the wait at most 1 s, the last job started at most 5 s after the last planned send. After a miss, higher rates are skipped in that repeat.

**Limit 1.** At least 100 jobs per second in three of three repeats: the limit of #419, for the reason given there (a thousand times the planned average).

- Met: the page says so, and the rate reached.
- Missed: the page says so and names the container that was at its processor limit (90% or more), if one was. The move stays, because the planned load is 0.1 jobs per second; if Postgres or Redis is the limit, an issue is filed.

**A sender that is late.** If a step is missed while p95 of the sender's own delay is over 50 ms, the step says nothing about the queue. It is taken again, at most three times in all; after that the rate counts as the test driver's limit, not the queue's. If that happens at 100 or below, limit 1 is not judged.

**Repair with a long queue.** ADR 0019 would be opened again if the repair loop became slow with a long queue, because it reads all unfinished rows and all waiting messages. One pass is timed three times with 1,000, 10,000 and 100,000 waiting books, with the workers stopped.

**Limit 2.** With 10,000 waiting books every pass ends within 10 s, where the worker cuts it off; a pass that is always cut off repairs nothing. 10,000 is several days of the largest planned load. Reported without a limit: the other sizes, and the time to send every message again after Redis has lost them all, because the worker hands out no jobs meanwhile.

**Not measured:** the effect on search, which #419 found too noisy to judge, and the old Postgres queue on this machine. Rates here are not comparable with those of #419, which ran on a PC.

## Part 2: memory and database connections per job process

**Question.** Each job now has its own process with its own pool of up to 15 connections. Does a job need more than one, and how much memory does one more job take?

**What runs.** `experiments/load/worker_bench.py`, on a GitHub-hosted runner. The older figures ([load test](../../docs/benchmarks/load-test.md), "Jobs per worker against more workers") are from a laptop and are not compared by speed.

- `drain`: 150 waiting 10-page PDFs, for 1x1, 1x4, 1x8 and 4x1 (workers x jobs), three rounds.
- `big`: eight 500-page PDFs, for 1x1, 1x4, 1x6 and 1x8, three rounds. 1x6 was added after a trial in which 1x8 reached the memory limit.

A second connection used at any moment shows up although connections are counted only once a second: a pool keeps up to 5 connections open once they have been opened.

**Decision about the pool.** If no worker ever has more connections than jobs plus one (the repair check), each job process and the repair check get exactly one connection. All runs are then repeated with that setting, and it stays only if every job succeeds at its first attempt: a job that needed a second connection would wait 30 s for it and fail. If a worker has more, the pool gets the size that was seen.

**Limits,** as in #467: no worker is killed for memory, and its highest memory stays under 90% of 768 MB with big books. The documentation states the largest number of jobs that meets both, and what each further job takes.

**Not measured:** scanned books, whose pages are read by a separate program (tesseract) that needs memory of its own.

## Added on 2026-12-25 after the first run

**Part 1 stopped in repeat 3** through a fault of the measuring program: after a missed rate it emptied the tables while jobs were still writing, and the two blocked each other. The program now lets those jobs end first. The part is run again as a whole; no rate, limit or rule changed. The lines of the stopped run (two whole repeats) are kept in `results/shipped-stopped.jsonl` and reported next to the new ones.

**Part 2:** no worker had more connections than jobs plus one, so each job process and the repair check now get one connection, and all runs are repeated with that, as planned above. The first runs are kept as `../load/results/*-celery-r*-pool15.json`.

## Added on 2026-12-25 after the second run, before the third

**The second run found a fault in the app.** All rate steps and the repair passes with 1,000 and 10,000 waiting books are complete. With 100,000 the first pass failed: the repair check used the Redis connection made for chat requests, which gives up after 0.25 s without an answer. The check now has a connection of its own that waits up to 10 s, the time after which a pass is cut off anyway.

**Third run:** only the repair passes, all three sizes, with the fixed code (`shipped.sh repair`). Limit 2 and the sizes are unchanged. The rate steps are not repeated, because the change does not touch sending or receiving; the second run counts for them. The repair passes of the second run are reported next to the new ones.
