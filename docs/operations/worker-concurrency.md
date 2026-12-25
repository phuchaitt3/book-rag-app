# Upload jobs per worker

`WORKER_CONCURRENCY` sets how many uploaded books one worker reads and embeds at the same time, each in a process of its own. The default is 1. To get more done, start more workers; raise this number only when the embedding service has room to spare.

## Why the default is 1

A worker mostly waits for the embedding service, so several jobs at once help only if that service answers several requests at once. Ollama with default settings does not: with bge-m3 on one laptop graphics card it did 0.15 requests per second with 1, 2, 4 and 8 requests in flight, and one request already kept the card 98% busy. More jobs then finish no book sooner, make each request wait longer, those of questions included ([measured](../benchmarks/uploads-and-questions.md)), and return more books to the queue at every stop.

## The figures are from before the move to Redis

Everything measured on this page comes from the old queue ([#467](https://github.com/phuchaitt3/book-rag-app/issues/467)), where all jobs of a worker ran in one process and shared one set of database connections. Now each job has its own process and connections ([ADR 0019](../adr/0019-celery-and-the-job-row-decides.md)). **The figures for memory and connections do not hold any more until they are measured again;** books per second and processor use may differ too. That one Ollama server gains nothing from parallel requests does not depend on the queue.

## When to raise it

When the embedding service finishes at least 25% more with two requests at once, for example a hosted service or an Ollama server set to several slots. Neither has been tested here, and a hosted service's rate limit counts too. `experiments/load/embed_parallel.py` measures it for Ollama.

Measured with the old queue, on one laptop with a fake embedder that is never busy, so this is the best case (300 waiting 10-page PDFs, two rounds, 1 CPU per worker; [load test](../benchmarks/load-test.md), "Jobs per worker against more workers"):

| Workers x jobs | Books per second | Worker CPU, median |
|---|---|---|
| 1x1 | 2.1 | 13% |
| 1x4 | 7.0 to 7.1 | 49 to 50% |
| 1x8 | 12.0 to 12.7 | 88% |
| 4x1 | 7.8 to 8.0 | 14 to 15% |

At 8 jobs the worker's CPU is nearly full, so more than 8 should gain little (not run).

## What changes with more than one

- **Database connections.** They now grow with the number of jobs. Each job process may open up to 15, plus one per worker for the check that repairs the queue. With one API process (20) and the web app (5), one worker with 4 jobs can reach 86 of the 97 allowed, and one with 8 jobs 146, which is too many. This is computed from the settings; a job is expected to use one at a time, which is not measured yet.
- **Memory.** Each job process has its own memory, so expect clearly more than with the old queue, where eight 500-page PDFs at once took 127 MB with 1 job and 207 MB with 8. Not measured yet.
- **PDF reading no longer takes turns.** The PDF library allows one reader per process, and each job has its own process, so several jobs read at once and use more processor time together.
- **Stopping.** All running jobs share the same `SHUTDOWN_TIMEOUT` (20 s). Those not finished by then go back to the queue and start again from the beginning. Checked with 4 jobs on the old queue: the stop took 21 s, all 4 went back, and each then succeeded once. Docker kills a container after 10 s by default, so `compose.yaml` gives the worker 30 s (`stop_grace_period`); see [shutdown.md](shutdown.md).
- **A kill.** Another worker returns every running job to the queue after about a minute ([failure modes](failure-modes.md)), and each starts again from the beginning, so more jobs mean more work repeated.

## More workers

The way to grow: `docker compose up --scale worker=2`, or more containers on a platform. Workers share the queue and need no other setting.

- **At most three** with the default pools, one job each and one API process: they can reach 73 connections of 97 (computed). A fourth would leave no room for a second API process. Above that, raise `max_connections` or make the pools smaller first.
- **They share the embedding service.** More workers on one Ollama server send the same parallel requests as more jobs, so they should not help either (concluded from the measurement above, not run).
- **Scale on the queue, not on CPU.** A worker with a full queue was only 13% busy (old queue), so a CPU rule would never add one. Watch how many books wait, or how long the oldest has waited.
