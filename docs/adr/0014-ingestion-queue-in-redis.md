# 0014: The ingestion queue moves to Redis

**Status:** Accepted (how it is built: [ADR 0019](0019-celery-and-the-job-row-decides.md))   **Date:** 2026-12-24
**Decided by:** owner   **Confidence:** medium
**Supersedes:** [ADR 0004](0004-ingestion-queue-in-postgres.md)

## Context

Uploading a book starts a job of several minutes in a separate worker. ADR 0004 put the queue into the app's Postgres, because the volume is small and every extra service costs effort. It named a separate Postgres as the next step and a broker only after that.

The project's first goal is evidence of scalability, so the queue was measured against Redis ([results](../benchmarks/queue-compare.md), one PC, 2026-12-24). The planned load is about 0.1 jobs per second on average, for thousands of uploads per day (an estimate, not measured). The limit set beforehand was 100 jobs per second, held in three of three repeats, without slowing search.

Requirements from ADR 0004 stay: a job survives a restart, two jobs for one book never run together, and the user can see a job's status.

## Options considered

- **A. Keep the queue in the app's Postgres.** Nothing new to run, and no two jobs for one book overlap. It held 50 jobs per second and was at its edge at 100.
- **B. The same, with commits that do not wait for the disk.** One setting. It held 200, but search was slower than the limit allows, in a noisy measurement. A power cut can lose the last moments of queue changes.
- **C. A separate Postgres for the queue.** The same library and code. As it comes it missed 50 jobs per second in two of three repeats; with the setting of B it met every limit and held 100. A second database server to run.
- **D. Redis with a Python task library.** It held 400, and is described as the most common setup for Python background jobs. A new kind of service, and the library lacks a lock per book and dependable recovery of a killed worker's jobs.

## Decision

The ingestion queue moves from Postgres to Redis (D). The app's own `ingestion_jobs` row, which the user sees, stays in Postgres. Library, persistence and hosting are settled in #502; until it merges, the app keeps running on the queue of ADR 0004.

## Why

The owner chose Redis on two conditions: it scales further, and it is the common standard. The first is measured: 400 jobs per second against 200 for the best Postgres form. The second rests on weak evidence (search summaries, no usage survey).

The choice is not forced by load. All forms but the plain separate server held 50 jobs per second, hundreds of times the planned average, and option C with the setting would have met every limit with less new code. The agent that measured recommended keeping Postgres for that reason. The owner decided before option C was measured; agents read the decision as not depending on that result.

The answer would change if the work in #502 to make Redis safe turns out larger than running a second Postgres, or if no affordable Redis host fits the deployment. Option C with the setting is then the fallback.

## Consequences

- More headroom: the queue no longer waits for one disk flush per job, and no longer competes with search for the database.
- Redis becomes available to shared rate limits and caching ([#399](https://github.com/phuchaitt3/book-rag-app/issues/399), [#408](https://github.com/phuchaitt3/book-rag-app/issues/408)).
- One more stateful service to run, back up, watch and possibly pay for.
- **We must build what Procrastinate gave us.** Without our own lock, 50 of 50 pairs of jobs for one book overlapped. A job longer than the re-delivery time (10 minutes by default) runs again while still running. On a quiet queue, half of a killed worker's jobs had not finished after 13 minutes. #502 is done only when each has a passing test.
- Postgres and Redis can disagree about a job, so #502 must find and repair that. Redis saving once per second can lose about the last second of jobs in a power cut.
- Until the move, jobs of a killed worker stay stuck in the present queue ([#503](https://github.com/phuchaitt3/book-rag-app/issues/503)).
- Next step as load grows: the embedding of chunks is expected to be the first limit, not the queue.

## Change log

- 2026-12-24: written with the measurements of [#419](https://github.com/phuchaitt3/book-rag-app/issues/419).
- 2026-12-25: status Accepted; the move is built, with library and saving to disk settled in ADR 0019 ([#502](https://github.com/phuchaitt3/book-rag-app/issues/502)).
