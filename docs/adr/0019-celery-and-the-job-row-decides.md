# 0019: Celery carries the upload queue, and the job row in Postgres decides

**Status:** Accepted   **Date:** 2026-12-25
**Decided by:** owner (Celery), agents (the rest)   **Confidence:** medium
**Builds on:** [ADR 0014](0014-ingestion-queue-in-redis.md)

## Context

[ADR 0014](0014-ingestion-queue-in-redis.md) moved the upload queue to Redis and left the library, the saving to disk and the hosting open. Three things make the choice harder than "add a queue":

- **Jobs are long.** A book takes minutes, sometimes over an hour. Queue libraries on Redis hand a job out again when it takes too long, which is right for a dead worker and wrong for a slow book.
- **Two stores can disagree.** The reader sees the job's row in Postgres, while the message is in Redis. A power cut, a restart or a killed worker can leave a row without a message or a message without a use.
- **Failures measured in [#419](../benchmarks/queue-compare.md) must not come in:** two jobs for one book overlapped, long jobs ran twice, and jobs of a killed worker stayed stuck.

The planned load is about 0.1 jobs per second on average (an estimate), so the job rate does not separate the libraries.

## Options considered

The library:

- **A. Celery.** By far the most used of the four (29,434 stars on GitHub; the others 906 to 10,719, read 2026-12-25). Runs each job in a process of its own, so a crash takes down one job. Its jobs are not asynchronous code, and it has no process pool on Windows.
- **B. SAQ.** Asynchronous like the app, with a life sign per job and recovery of a killed worker's jobs built in, which is less code of ours. Small community, needs an older Redis client than the app uses, and a race in its recovery was fixed only days before, after the latest release.
- **C. RQ.** Simple, one process per job. As read in its source, a planned stop waits for the running job without a limit, longer than a platform allows.
- **D. Taskiq.** Asynchronous, and measured in #419, where it showed all three failures above.

What decides when the two stores disagree:

- **E. The queue decides,** as these libraries intend. Less code, but each failure above then depends on the library's own recovery, and an upload fails when Redis is away.
- **F. The job row decides.** The message only tells a worker to look at the row. More code of ours, but the queue can be rebuilt at any time.

## Decision

The queue runs on Celery (A), and the row in `ingestion_jobs` decides (F). A run takes a lease on its book, a key in Redis that expires unless it is renewed, and one repair check in the workers brings the queue and the leases back in line with the rows. Redis runs as the app's own container and saves to disk once per second.

## Why

**Celery** was the owner's choice. It fits the second condition of ADR 0014, a common standard, best; the number of stars is a weak measure of that. Before building, one trial settled the main doubt: a stopping Celery worker does return its running book within the grace time. Celery does not recover a killed worker's job sooner than after an hour by default, so our own check is needed. Because that check does not rely on the library, the weaknesses of Celery on Redis matter less.

**The row decides,** because it is written before the upload is confirmed and it is what the reader sees. It turns every failure into one of two cases, a waiting row without a message or a running row without a lease, and one check handles both. That no accepted upload is lost no longer depends on Redis or on the library.

This is the agents' judgement, supported by a test for each failure ([failure modes](../operations/failure-modes.md)). No step of the design had to change when the tests ran. The answer would change if the repair check turned out to be a load on the database with very long queues (it reads all unfinished rows), or if jobs had to start within seconds of a failure, which it does not offer.

## Consequences

- Uploads are accepted while Redis is away, after at most 2 seconds, and are processed once it is back.
- A waiting book never fails because the queue is long; before, it did after an hour ([#555](https://github.com/phuchaitt3/book-rag-app/issues/555)).
- Repair takes time: about half a minute for a lost message, about a minute for a killed worker.
- We maintain the lease and the repair check ourselves, about 230 lines.
- Each job has its own process with its own database connections, so several jobs at once cost more memory and connections than before. Neither is measured yet ([worker concurrency](../operations/worker-concurrency.md)).
- A stop with a job running takes the whole grace time, also when the job ends sooner.
- On Windows the worker runs one job at a time, for development only; the tests with real processes need Linux.
- Redis now holds something worth keeping, though losing it costs only the time to rebuild the queue. A hosted Redis is chosen with the deployment ([#23](https://github.com/phuchaitt3/book-rag-app/issues/23)).
- Next step as load grows: the embedding of chunks is still expected to be the first limit, not the queue.

## Change log

- 2026-12-25: written with the build ([#502](https://github.com/phuchaitt3/book-rag-app/issues/502)).
