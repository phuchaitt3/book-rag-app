# Upload jobs per worker

`WORKER_CONCURRENCY` sets how many uploaded books one worker reads and embeds at the same time, each in a process of its own. The default is 1. To get more done, start more workers; raise this number only when the embedding service has room to spare.

## Why the default is 1

A worker mostly waits for the embedding service, so several jobs at once help only if that service answers several requests at once. Ollama with default settings does not: with bge-m3 on one laptop graphics card it did 0.15 requests per second with 1, 2, 4 and 8 requests in flight, and one request already kept the card 98% busy. More jobs then finish no book sooner, make each request wait longer, those of questions included ([measured](../benchmarks/uploads-and-questions.md)), and return more books to the queue at every stop.

## When to raise it

When the embedding service finishes at least 25% more with two requests at once, for example a hosted service or an Ollama server set to several slots. Neither has been tested here, and a hosted service's rate limit counts too. `experiments/load/embed_parallel.py` measures it for Ollama.

**At most 6 jobs with the 768 MB a worker has in the load test,** or 2 with `VECTOR_STORE=qdrant` (calculated, on the safe side). Each job needs memory of its own, see below.

Measured on 2026-12-25 with a fake embedder that is never busy, so this is the best case (150 waiting 10-page PDFs, three rounds, 1 CPU and 768 MB per worker, on a GitHub-hosted runner; [plan](../../experiments/queue-compare/PREREG-502.md)):

| Workers x jobs | Books per second | Worker CPU, median | Memory per worker, highest |
|---|---|---|---|
| 1x1 | 2.5 | 10 to 13% | 150 MiB |
| 1x4 | 9.7 to 9.9 | 49 to 53% | 372 MiB |
| 1x8 | 15.6 to 16.6 | 90 to 100% | 668 MiB |
| 4x1 | 9.0 to 9.9 | 14 to 15% | 149 MiB |

At 8 jobs the worker's CPU is full, so more jobs would not help. The [older figures](../benchmarks/load-test.md) (#467) are from a laptop and the queue in Postgres; do not compare the speeds.

## What changes with more than one

- **Database connections.** One for each job, plus one for the check that repairs the queue: 2 for a worker with one job, 7 with 6. That is the most a worker can open, and every job in the runs above and below succeeded with it at the first attempt. With `VECTOR_STORE=qdrant` the check of the vectors takes one more while it runs, in one worker at a time.
- **Memory.** About 80 MiB for each further job. With eight 500-page PDFs waiting, a worker's highest memory in three rounds was 201 MiB with 1 job, 433 to 440 with 4, 610 to 618 with 6, and 768 with 8: its whole limit. None was killed and no job was retried, but 8 leaves no room, and the limit set before the runs was 90% (691 MiB). For more jobs give the worker more memory, or start another worker. With `VECTOR_STORE=qdrant` the check of the vectors is one more process, for as long as it runs: about 105 MiB of its own with nothing to repair and up to 195 while it fills Qdrant. Each job also copies its book there, for which its process grew by up to 66 MiB ([both measured](../benchmarks/qdrant-ships.md#the-check-that-keeps-qdrant-in-step), in six runs). Added to the figures above that is about 610 MiB with 2 jobs and 750 with 3, over the limit, so plan for 2 (calculated, an upper bound). A whole worker with Qdrant has not been measured ([#559](https://github.com/phuchaitt3/book-rag-app/issues/559)). Scanned books need more: Tesseract runs beside the job and was not measured.
- **PDF reading no longer takes turns.** The PDF library allows one reader per process, and each job has its own process, so several jobs read at once and use more processor time together.
- **Stopping.** All running jobs share the same `SHUTDOWN_TIMEOUT` (20 s). Those not finished by then go back to the queue and start again from the beginning. Checked with 4 jobs on the old queue: the stop took 21 s, all 4 went back, and each then succeeded once. Docker kills a container after 10 s by default, so `compose.yaml` gives the worker 30 s (`stop_grace_period`); see [shutdown.md](shutdown.md).
- **A kill.** Another worker returns every running job to the queue after about a minute ([failure modes](failure-modes.md)), and each starts again from the beginning, so more jobs mean more work repeated.

## More workers

The way to grow: `docker compose up --scale worker=2`, or more containers on a platform. Workers share the queue and need no other setting.

- **Database connections are not the limit any more.** A worker with one job takes 2. One API process and the web app take 21 of the 97 allowed, which leaves room for more than thirty such workers (calculated).
- **They share the embedding service.** More workers on one Ollama server send the same parallel requests as more jobs, so they should not help either (concluded from the measurement above, not run).
- **Scale on the queue, not on CPU.** A worker with a full queue was only 10 to 13% busy, so a CPU rule would never add one. Watch how many books wait, or how long the oldest has waited.
