# Running and scaling

Part of [how it works](README.md). Nothing is hosted yet: every measurement linked here comes from a single machine.

## What runs

`pnpm stack:up` starts these containers: web app, API, worker, Postgres, Redis and the file store, plus two that run once to create the tables. The models are apart:

- **Embedder and answer model:** Ollama, either on the host or added with `pnpm stack:up:ollama`.
- **Reranker:** its own container, added with `compose.reranker.yaml`, and it needs an NVIDIA card. Ollama cannot serve a reranker.

Commands and settings are in the [README](../../README.md#run-locally).

## What can be copied, and what is shared

| Part | More copies? | What to know |
|---|---|---|
| API | yes, behind a load balancer | It keeps no conversation, and the limits are counted in Redis, so any copy can take any request ([how](../operations/api-processes.md)) |
| Worker | yes, started side by side | The queue hands each job to one of them. They share one embedder, so more workers do not help once it is busy ([how](../operations/worker-concurrency.md)) |
| Postgres | one | It accepts 97 connections by default, which caps the copies: at most three API processes with one worker, or three workers with one API process, before the pools or the limit are changed |
| Web app | yes, not tested | Sign-in sessions and the counts of failed sign-ins are in Postgres, so copies share them. Each copy adds up to 5 database connections |
| Redis | one | It holds only short-lived counts. If it stops, answers continue and each API process counts alone |
| File store | one | Locally a single container. Any S3-compatible service can replace it by changing settings |
| Model servers | one of each | Every question and every upload uses the embedder; every answer uses the answer model |

## Two limits

- **Per user, 30 questions a minute:** stops one person taking more than their share.
- **For everyone, 4 answers in progress:** protects the model server, which works on a fixed number of answers and queues the rest. A hundred people asking once each pass the first limit and would still flood it ([ADR 0015](../adr/0015-shared-limit-on-answers-in-progress.md)).

The 4 was measured for Ollama on one laptop graphics card. Another model server needs its own number.

Uploads have no such limit. One user can queue any number of books, each within the [size limits](upload.md#in-the-api), and everyone else's uploads wait behind them ([#550](https://github.com/phuchaitt3/book-rag-app/issues/550)).

## What gives way first

- **Many readers, models faked:** the API process, because its one processor core fills up. One process is at its edge at about 160 people chatting plus 160 reading (it passed there in the first test, then in one round of two); two containers did about 1.5 times the work of one ([load test](../benchmarks/load-test.md)).
- **Many questions, real model:** the model server. Without the shared limit most questions failed under three times its capacity; with it none failed, and the surplus was told to try again (same page, "Answers in progress").
- **Many uploads, real embedder:** the embedder. One request already keeps the graphics card busy, so more jobs at once finish no sooner ([measured](../operations/worker-concurrency.md)).
- **Questions during an upload:** with both models on one graphics card, the answer model. In a test of 159 questions during one upload, 21 failed. The wait for the embedder itself is short, because an upload sends one chunk per request ([measured](../benchmarks/uploads-and-questions.md), [ADR 0017](../adr/0017-one-chunk-per-embedding-request.md)).
- **Many books:** search across ten large books misses its target first, already at 200,000 chunks in the database. With books of 1,000 chunks it holds up to 500,000 ([pgvector at scale](../benchmarks/pgvector-scale.md); next step [#521](https://github.com/phuchaitt3/book-rag-app/issues/521)).
  - **At 200,000 chunks it is inaccurate.** Postgres uses the vector index, which missed about one in ten of the 30 nearest chunks. The likely reason is its short list of candidates; a longer list is tested next.
  - **At 500,000 it is slow.** Postgres reads all chunks of the ten books instead. That misses nothing and usually takes about 0.2 seconds, but 39 to 65 of 300 searches took over a second. The cause was not found.

**Not measured:** the whole app with many users and real models, and the answer quality of the default 0.5B model.

## Open choices

- Moving the upload queue to Redis: decided, not built ([#502](https://github.com/phuchaitt3/book-rag-app/issues/502)).
- Where the app runs as it grows ([#512](https://github.com/phuchaitt3/book-rag-app/issues/512); it does run on Kubernetes, [checked](../benchmarks/kubernetes.md) with fake models), and the first deployment ([#23](https://github.com/phuchaitt3/book-rag-app/issues/23)).
- Who runs the answer model once the app is hosted: a paid vendor first, because a rented graphics card costs money even when idle. Which vendor is not chosen. Book text would then leave our servers ([ADR 0013](../adr/0013-hosted-answer-model-first.md)).

## Watching and stopping it

[Service levels](../operations/slo.md), the [runbook](../operations/runbook.md) for alerts, [tracing](../operations/tracing.md) of one request, and what happens to running answers and jobs at [shutdown](../operations/shutdown.md).

## Where to look in the code

`compose.yaml` and the other `compose.*.yaml` files; `apps/api/src/book_rag_api/config.py`, `rate_limit.py` and `answer_slots.py`; `apps/worker/src/book_rag_worker/config.py`.
