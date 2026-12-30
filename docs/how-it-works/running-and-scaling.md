# Running and scaling

Part of [how it works](README.md). Nothing is hosted yet: every measurement linked here comes from a single machine. The setup for a server is ready ([hosting](../operations/hosting.md)).

## What runs

`pnpm stack:up` starts these containers: web app, API, worker, Postgres, Qdrant, Redis and the file store, plus two that run once to create the tables. The models are apart:

- **Embedder and answer model:** Ollama, either on the host or added with `pnpm stack:up:ollama`.
- **Reranker:** its own container, added with `compose.reranker.yaml`, and it needs an NVIDIA card. Ollama cannot serve a reranker.

Commands and settings are in the [README](../../README.md#run-locally).

On a server a proxy comes in front and is the only part with open ports; the answers come from Groq instead of Ollama, and Cloudflare embeds books and questions, with Ollama as the stand-in ([hosting](../operations/hosting.md)).

## What can be copied, and what is shared

| Part | More copies? | What to know |
|---|---|---|
| API | yes, behind a load balancer | It keeps no conversation, and the limits are counted in Redis, so any copy can take any request ([how](../operations/api-processes.md)) |
| Worker | yes, started side by side | The queue hands each job to one of them. They share one embedder, so more workers do not help once it is busy ([how](../operations/worker-concurrency.md)) |
| Postgres | one | It accepts 97 connections by default, which caps the copies: at most five API processes with one worker, before the pools or the limit are changed ([how](../operations/api-processes.md)). Workers take few: one for each job at once, plus two for the checks of the queue and of Qdrant ([how](../operations/worker-concurrency.md)) |
| Qdrant | one | It holds a copy of the vectors. If it stops, questions get "search is unavailable" and uploads wait up to 10 minutes at their last step. If its data is lost, a worker fills it again from Postgres: about 3 minutes for 200,000 chunks ([ADR 0020](../adr/0020-vector-search-in-qdrant.md)). A collection made before [#642](https://github.com/phuchaitt3/book-rag-app/issues/642) has [one rebuild step](../operations/runbook.md#removing-the-extra-graph-links-for-words) |
| Web app | yes, not tested | Sign-in sessions and the counts of failed sign-ins are in Postgres, so copies share them. Each copy adds up to 5 database connections |
| Redis | one | It holds the upload queue and the short-lived counts behind the limits, and saves to disk once per second. If it stops, answers continue and each API process counts alone; uploads are accepted and wait until it is back. If its data is lost, the workers rebuild the queue from Postgres ([ADR 0019](../adr/0019-celery-and-the-job-row-decides.md)) |
| File store | one | Locally a single container. Any S3-compatible service can replace it by changing settings |
| Model servers | one of each | Every question and every upload uses the embedder; every answer uses the answer model |

## Two limits on questions, one on uploads

- **Per user, 30 questions a minute:** stops one person taking more than their share.
- **For everyone, 4 answers in progress:** protects the model server, which works on a fixed number of answers and queues the rest. A hundred people asking once each pass the first limit and would still flood it ([ADR 0015](../adr/0015-shared-limit-on-answers-in-progress.md)).
- **Per user, 3 unfinished books:** a book counts while it waits or is being processed. The next upload is refused with the reason, and there is room again when one of the three finishes, fails or is deleted. Workers take books in the order they came, so without this limit everyone waits behind one person's fifty books. In a test with fake models, a second user waited 16.0 s behind a user who sent 20 books, 3.2 s with the limit, and 1.0 s with nobody in front (medians of 3 runs, [results](../benchmarks/upload-limit.md)).

The 4 was measured for Ollama on one laptop graphics card. Another model server needs its own number.

The 3 is a judgement, because there is no real traffic to derive it from; `MAX_UNFINISHED_BOOKS` changes it. The count is read from the job records in Postgres and not from the queue, so it holds for several API copies and also when Redis is away. Uploads per hour were not limited instead, because that does not shorten a queue that is already long. Taking turns between users would refuse nobody, but it is not built: workers take books in the order they came.

It does not shorten a queue that many users with a few books each make together; that needs more workers.

## What gives way first

- **Many readers, models faked:** the API process, because its one processor core fills up. One process is at its edge at about 160 people chatting plus 160 reading (it passed there in the first test, then in one round of two); two containers did about 1.5 times the work of one ([load test](../benchmarks/load-test.md)).
- **Many questions, real model:** the model server. Without the shared limit most questions failed under three times its capacity; with it none failed, and the surplus was told to try again (same page, "Answers in progress").
- **Many uploads, real embedder:** the embedder. One request already keeps the graphics card busy, so more jobs at once finish no sooner ([measured](../operations/worker-concurrency.md)).
- **Questions during an upload:** with both models on one graphics card, the answer model. In a test of 159 questions during one upload, 21 failed. The wait for the embedder itself is short, because an upload sends one chunk per request ([measured](../benchmarks/uploads-and-questions.md), [ADR 0017](../adr/0017-one-chunk-per-embedding-request.md)).
- **Many books:** the search in Qdrant. At 1,000,000 synthetic chunks, chats over ten books of 2,500 chunks held 5 searches a second, where 20 are wanted; Postgres held 5 too. That was before the extra links for words were turned off. Since then only the keyword search is measured at this size: about 19 ms of processor time in one finished part (one session, 600 searches). The rate is not ([#659](https://github.com/phuchaitt3/book-rag-app/issues/659)). Ten books of 1,000 chunks held 40 and 57, Postgres 10 ([measured](../benchmarks/qdrant-keyword.md), 2 runs, 4 processors). Before Qdrant it was the search by meaning, already at 200,000 chunks ([pgvector at scale](../benchmarks/pgvector-scale.md)).

**Not measured:** the whole app with many users and real models, and the answer quality of the default 0.5B model.

## Where it runs, and when it grows

<!-- numcheck: ok: 60% is a setting, not a result -->

Decided, not deployed yet ([ADR 0018](../adr/0018-one-fixed-copy-on-one-server.md)):

1. **First: one copy of each part on one server.** Nothing adds copies by itself. One API copy carries more than the model side does.
2. **More API copies when the processor is busy:** above 60% of a copy's limit through a busy hour, while few questions are refused for lack of an answer place. Five copies are the most before the database's connection limit has to change, four if an update starts an extra one.
3. **More workers when books wait,** and only once the embedder can serve several requests at once.
4. **Then a managed platform** that adds copies on processor use: when the peak is short, or when one lost server may no longer stop the app. Kubernetes only if such a platform lacks something; the app does run on it ([checked](../benchmarks/kubernetes.md) with fake models).

Both signals were compared with others under a jump in load ([measured](../benchmarks/scaling.md)).

## Open choices

- The first deployment: which server, at what price ([#23](https://github.com/phuchaitt3/book-rag-app/issues/23)).
- Who runs the answer model once the app is hosted: a paid vendor first, because a rented graphics card costs money even when idle. Which vendor is not chosen. Book text would then leave our servers ([ADR 0013](../adr/0013-hosted-answer-model-first.md)).

## Watching and stopping it

[Service levels](../operations/slo.md), the [runbook](../operations/runbook.md) for alerts, [tracing](../operations/tracing.md) of one request, and what happens to running answers and jobs at [shutdown](../operations/shutdown.md).

## Where to look in the code

`compose.yaml` and the other `compose.*.yaml` files; `apps/api/src/book_rag_api/config.py`, `rate_limit.py`, `answer_slots.py`, `books.py` and `jobs.py` (the upload limit); `apps/worker/src/book_rag_worker/config.py`.
