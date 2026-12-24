# Pre-registration: Postgres job queue against a Redis queue (#419)

Written 2026-12-24, before any measured run. Short trial runs (`--smoke`) only look for bugs. A limit, step or rule changed after a measured run has been seen makes the affected result exploratory, and the result page says so.

Plan: Opus 5.6, 2026-12-24, re-analysed from the issue text; not checked by anyone else.

## Question and decision

Up to which job rate does ingestion stay in Postgres ([ADR 0004](../../docs/adr/0004-ingestion-queue-in-postgres.md)), and is Redis the next step after that? The answer also says whether the app gets a Redis at all (#399 and #408 would then use it).

## What is compared

| | Postgres | Redis |
|---|---|---|
| Library | Procrastinate 3.10.0, the version the app ships | Taskiq 0.13.0 with taskiq-redis 1.2.4, streams |
| One job per book | the library's lock, as the app uses it | none in the library; a Redis lock written here |
| Saved to disk | every commit | once per second (Redis's usual setting, its faster case) |
| Finished jobs | kept, as in the app | removed from the stream's pending list, stream kept |

Taskiq was chosen over arq (its authors now only maintain it), Celery (its workers do not run the app's asynchronous code directly) and a hand-written queue (ADR 0004 already rejects that for Postgres). Of Taskiq's Redis brokers only the streams one gives an unfinished job to another worker.

Both use two worker processes with up to 20 jobs each, on the same machine and in the same container image. A job waits 10 ms and does nothing else, so the queue is the limit. Each job has its own book. The app's own job row in Postgres is needed with either queue and is left out.

Containers: database 1 processor and 1 GB; Redis 1 processor and 1 GB; the driver (producer, workers, search probe) 2 processors.

## Load

- **Rates:** 10, 50, 100, 200, 400, 800 and 1,600 jobs per second, 30 s each, so 300 to 48,000 jobs per step. Jobs are sent at fixed times whether or not earlier ones have finished, and the wait is counted from the planned send time.
- **Stop rule:** a queue **keeps up** at a rate if all jobs were sent and started, p95 from planned send to start is at most 1 s, and the last job starts at most 5 s after the last planned send. After the first rate it does not keep up with, higher rates are skipped for that queue in that repeat.
- **Repeats:** three, with the order of the two queues alternating. A rate counts as held only if it is held in all three.
- **Search probe:** during every step the app's own search (vector and keyword together, one book) runs 5 times per second on the same Postgres, over 20,000 made-up chunks in 50 books. Before each repeat the probe runs 30 s with no jobs.
- **History:** after the ramp, one step at 100 jobs per second with 500,000 finished jobs already in the Postgres queue's tables, because the app never deletes them.

## Limits, with their reasons

1. **Rate:** Postgres holds at least 100 jobs per second. The study note's largest case is thousands of uploads per day, about 0.1 per second on average. Ten times that covers a busy hour, and another hundred times is headroom. The two factors are judgements.
2. **Search:** at 100 jobs per second, p95 of the probe with the Postgres queue is at most 20% or 10 ms (whichever is larger) above p95 with the Redis queue at the same rate, comparing medians of the three repeats. 20% is a judgement.
3. **History:** limit 1's definition of keeping up also holds with 500,000 finished jobs.
4. **Failure cases:** no job is lost, and two jobs for one book never run at the same time.

## Failure cases, both queues

- **Worker killed** with jobs running and waiting, then a new worker started: which jobs finish, which stay stuck, and how long until a job that was running is run again.
- **Queue server killed** with jobs waiting, then started again: how many of them still run.
- **Two jobs for one book** sent together, 50 books: how many pairs overlap; for Redis without and with the added lock.
- **A job longer than Redis's re-delivery time** (10 minutes by default; 5 s here, with a 15 s job): how many times it runs. Ingestion takes minutes, so this case is real for the app.

## Decision rule

- Postgres meets all four limits: **keep** ADR 0004, add the measured rate as the point to revisit, no Redis for the queue.
- Postgres misses limit 1, 2 or 3 and Redis does not: **supersede**, unless a setting that Postgres lacks today (deleting old jobs, a separate database) fixes it; that is then measured first.
- Postgres misses limit 4: report it as a defect with its own issue; it supersedes only if Redis passes the same case without code of our own.
- Both miss a limit: keep, and state the rate.

## Reported without a limit

Jobs per second completed, p50, p95 and p99 of the wait (p99 only from 1,000 jobs), processor use of Postgres and of Redis, table size, and how much code the Redis version needed.

## Known in advance

- Producer, workers and database share one 4-processor virtual machine on the PC, so the highest rates may be limited by the driver. The driver's own processor use is recorded, and a rate it limits is not reported as the queue's limit.
- 20,000 made-up chunks with random vectors: the probe shows a change in search time, not a realistic search time.

## Added on 2026-12-24 after the trial runs, before any measured run

- **A step ends** 6 s after its last planned send; jobs not sent or started by then count as missed (the limit is 5 s).
- **Warm-up:** before each step both workers finish a few throwaway jobs, which are not counted.
- **Driver at its limit:** a rate that a queue misses while the driver container uses 1.8 or more of its 2 processors is reported as the driver's limit, not the queue's. In a 5-second trial at 1,600 jobs per second the driver used 1.98 with Redis and 1.69 with Postgres.
- **Quiet queue:** the source of taskiq-redis 1.2.4 looks for unfinished jobs only right after it has received a new job. So the worker-killed and long-job cases run twice for Redis: on a quiet queue, and with one tiny new job per second. Postgres runs with the new jobs only.
- **Postgres recovery:** the app never restarts a job whose worker died; it marks the book's own row failed after 60 minutes. So the worker-killed case runs twice for Postgres: as the app is, and with the library's documented step that puts such jobs back, called every 5 s. A job that stays stuck in the first form but runs in the second is a missing call in the app, not a limit of the queue, and is filed as its own issue.
- **Server killed** means the process is killed, not the machine. What was written but not yet flushed to disk survives that, so the case does not test the one second that Redis can lose in a power cut.
- **Search probe:** the driver's own delay before each search is recorded next to the search time, because the probe shares the driver's processors with the workers.

## Added after an aborted run on 2026-12-24

The first measured run was stopped after its first step of each queue: other programs took the PC's processors, and both queues missed 10 jobs per second, which both had held in the trials. Its lines are kept in `results/aborted-busy-pc.jsonl` and are not used. No limit changed. One rule was added: a step is taken again, at most three times, when p95 of the driver's own lateness (before a send or a search starts) is over 50 ms while the driver uses less than 1.5 of its 2 processors. No queue can cause that lateness. The rejected steps stay in the results file, marked `machine_busy`; after three in a row the run stops, and that repeat is run again as a whole.

## Added on 2026-12-24 after a third trial, before any measured run

In a 5-second trial Postgres missed 100 jobs per second, which it had held in the trial before: sending stalled once for about 2 s while the driver was on time, cause unknown. No limit or rule changed, and such a step is not repeated: it counts against Postgres. The database now logs statements over 250 ms, lock waits and automatic vacuums, only to explain a stall if one comes back.

## Added on 2026-12-24 after the measured run was seen

What the run showed: Postgres missed limit 1 in repeat 1 already (100 jobs per second, p95 wait 1.31 s). The database log shows why. Every new job sends a `NOTIFY`, and Postgres lets only one transaction with a `NOTIFY` commit at a time, so each job waits for its own disk flush. All slow statements in the stalls were `COMMIT`, and the lock waited for is the one `NOTIFY` takes.

**Repeat 3 is run again as a whole.** From 13:42:06 to 13:44:17 another chat's stray process wrote about 118 MB to the disk and used about one processor (its own report on #419), and two chats were started on the PC around 13:39. Both fall in repeat 3. The first repeat 3 is kept in `results/disturbed-repeat-3.jsonl` and reported next to the new one. The reason comes from outside the results, but the decision was made after seeing them. It cannot change limit 1, which repeat 1 missed.

**The busy-PC check may reject a step wrongly.** All three rejected steps were Postgres, with the producer on time and only the search probe late, so a slow database may have delayed the probe. The result page gives the outcome with and without them.

**The setting to measure first, as the decision rule asks:** `synchronous_commit = off`, only on the queue's own connections. A commit then does not wait for the disk; after a power cut the last moments of queue changes (under about a second) can be lost, which is close to what the Redis setup here already accepts. Written before its first run:

- Three repeats: 30 s of the search probe alone; Redis at 100 jobs per second; Postgres as the app has it at 100; Postgres with the setting at all rates under the same stop rule; then the 500,000 finished jobs step at 100 with the setting. Repeat 2 takes the queues in the opposite order.
- It passes if it meets limits 1 to 3 unchanged, with limit 2 against Redis in the same repeats.
- Pass: keep ADR 0004 and adopt the setting in its own issue. Miss: ADR 0004 is superseded as the decision rule says.
- Not measured: the library without `NOTIFY` (workers asking every half second), which would keep full safety on disk but changes the library's own tables.
- **One more sign of a busy PC**, added after the trial of this part and before its measured run: at 100 jobs per second or less, a step in which the driver uses 1.5 or more processors is also taken again. In the measured run no such step used more than 0.97. In the trial, with the PC at 100%, one used 1.80 and even the search probe took 5 s, and the old rule let it pass.

## Second follow-up, added on 2026-12-24 before its first run: a separate database for the queue

Plan: Opus 5.6, 2026-12-24, not checked by anyone else. Written after all earlier results had been seen.

**Why:** the user decided on 2026-12-24 to move the queue to Redis and asked for this measurement as well. As we read that decision, the move does not depend on the result; the page reports what a separate database would have given.

**What:** the same library and image in a second Postgres container that holds only the queue, with 1 processor and 1 GB, the same settings and the same disk. Two forms: as the library comes, and with `synchronous_commit = off`, because the first follow-up showed that this setting fixes the rate and not the search time, so only the two together can be expected to fix both.

**Expected, so that the result can prove it wrong:** as it comes, the separate server fixes the search time but still misses 100 jobs per second in at least one repeat, because every new job still waits for its own disk flush. With the setting it meets limits 1 to 3.

**Steps:** three repeats: 30 s of the search probe alone; Redis at 100 jobs per second; Postgres as the app has it at 100; then each form at 50, 100, 200, 400 and 800 under the same stop rule; then 100 jobs per second with 500,000 finished jobs, each form. Repeat 2 takes the queues in the opposite order. 10 jobs per second is left out: every queue held it.

**Limits:** 1 to 3 unchanged, each form judged alone, limit 2 against Redis in the same repeats. The rules for a busy PC are unchanged.

**What each outcome says:**
- A form meets limits 1 to 3: staying on Postgres was possible at the planned load with a second server, at the price of one more Postgres to run. The page says so next to the reasons for Redis (its higher rate, common practice).
- Neither meets them: the rate or the search time still speaks for Redis.

**Known in advance:** the second server gets a processor of its own, as Redis has. All containers share one disk, so a flush of the queue can still slow the app's database a little. With either Redis or a separate database, a job can no longer be added in the same transaction as the app's own rows. The failure cases are not repeated: the library and its behaviour are the same.
