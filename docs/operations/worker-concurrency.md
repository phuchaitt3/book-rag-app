# Upload jobs per worker

`WORKER_CONCURRENCY` sets how many uploaded books one worker process reads and embeds at the same time. The default is 1. To get more done, start more workers; raise this number only when the embedding service has room to spare.

## Why the default is 1

A worker mostly waits for the embedding service, so several jobs at once help only if that service answers several requests at once. Ollama with default settings does not: with bge-m3 on one laptop graphics card it did 0.15 requests per second with 1, 2, 4 and 8 requests in flight, and one request already kept the card 98% busy. More jobs then finish no book sooner, make each request wait longer, those of questions included ([measured](../benchmarks/uploads-and-questions.md)), and return more books to the queue at every stop.

## When to raise it

When the embedding service finishes at least 25% more with two requests at once, for example a hosted service or an Ollama server set to several slots. Neither has been tested here, and a hosted service's rate limit counts too. `experiments/load/embed_parallel.py` measures it for Ollama.

Measured on one laptop with a fake embedder that is never busy, so this is the best case (300 waiting 10-page PDFs, two rounds, 1 CPU per worker; [load test](../benchmarks/load-test.md), "Jobs per worker against more workers"):

| Workers x jobs | Books per second | Worker CPU, median | Most database connections possible |
|---|---|---|---|
| 1x1 | 2.1 | 13% | 44 |
| 1x4 | 7.0 to 7.1 | 49 to 50% | 44 |
| 1x8 | 12.0 to 12.7 | 88% | 44 |
| 4x1 | 7.8 to 8.0 | 14 to 15% | 101, over the limit of 97 |

At 8 jobs the worker's CPU is nearly full, so more than 8 should gain little (not run).

## What changes with more than one

- **Database connections.** The limit is 19 per worker however many jobs it runs; the highest measured was 13, with 8 jobs. The table adds one API process (20) and the web app (5).
- **Memory.** Eight 500-page PDFs at once took 127 MB with 1 job, 168 MB with 4 and 207 MB with 8. Those test files are small in bytes; uploads may be 50 MB, so several large real files at once can need more.
- **PDF reading takes turns.** The PDF library is not thread-safe, so only one job at a time reads a PDF; the others wait for it.
- **Stopping.** All running jobs share the same `SHUTDOWN_TIMEOUT` (20 s). Those not finished by then go back to the queue and start again from the beginning. Checked with 4 jobs: the stop took 21 s, all 4 went back, and each then succeeded once. Docker kills a container after 10 s by default, so `compose.yaml` gives the worker 30 s (`stop_grace_period`); see [shutdown.md](shutdown.md).
- **A kill.** Another worker returns every running job to the queue after about a minute ([failure modes](failure-modes.md)), and each starts again from the beginning, so more jobs mean more work repeated.

## More workers

The way to grow: `docker compose up --scale worker=2`, or more containers on a platform. Workers share the queue and need no other setting.

- **At most three** with the default pools and one API process (82 connections of 97). A second API process or container takes the place of one worker. Above that, raise `max_connections` or make the pools smaller first.
- **They share the embedding service.** More workers on one Ollama server send the same parallel requests as more jobs, so they should not help either (concluded from the measurement above, not run).
- **Scale on the queue, not on CPU.** A worker with a full queue was only 13% busy, so a CPU rule would never add one. Watch how many books wait, or how long the oldest has waited.
