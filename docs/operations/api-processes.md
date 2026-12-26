# API processes per container

`WEB_CONCURRENCY` sets how many API processes run in one container. The default is 1, and it stays 1 wherever a platform can add containers: FastAPI, Cloud Run and Kubernetes all recommend one process per container and more containers for more load.

## When to raise it

Only when one machine with Docker Compose is all there is, and the API's CPU is the limit. Give the container about one CPU per process; without more CPU, more processes only add memory and connections.

Measured with fake models on one laptop ([load test](../benchmarks/load-test.md), "API processes: 1, 2 and 4"), one CPU per process. "Users" is that many people chatting plus as many reading.

| Processes | Users carried in both rounds | Most database connections possible |
|---|---|---|
| 1 | below 160 (160 passed in one round of two) | 23 |
| 2 | 160 | 39 |
| 3 | not measured | 55 |
| 4 | 320 | 71 |
| 5 | not measured | 87, the most that fits in 97 |

## What changes with more than one

- **Database connections.** Each process has its own pools, up to 16 connections: 15 for requests, and one that only the health check uses, so that a busy process is not reported as a database outage ([#477](https://github.com/phuchaitt3/book-rag-app/issues/477)). The table adds one worker with one job (2, see [worker-concurrency.md](worker-concurrency.md)) and the web app (5); all of it is calculated from the settings. With `VECTOR_STORE=qdrant` add one, for the check of the vectors. Postgres allows 97 to ordinary users by default, so five processes is the most with the default settings. Until 2026-12-25 it was three, because the upload queue in Postgres held connections of its own. Above five, raise `max_connections` or make the pools smaller first.
- **Chat limit.** `CHAT_RATE_LIMIT` counts questions per signed-in user. Set `REDIS_URL` (Compose does) and all processes and containers share one count. Without it, or while Redis does not answer, each process counts by itself and a user gets up to that many times the number of processes; the API logs a warning when it falls back and a line when the shared count is back. A Redis outage does not stop the chat, but one that hangs adds up to about 0.25 s to each question.
- **Answer limit.** `ANSWER_LIMIT` (4) caps the answers in progress over all processes together, also through `REDIS_URL`, because they share one model server ([ADR 0015](../adr/0015-shared-limit-on-answers-in-progress.md)). Do not raise it when you add processes; raise it when the model server can work on more answers at once, after measuring ([load test](../benchmarks/load-test.md), "Answers in progress"). Without Redis each process counts alone, so the total can reach the limit times the number of processes. `ANSWER_MAX_WAITING` is per process. With Ollama on the processor the limit is 1, which `compose.ollama.yaml` sets.
- **Metrics.** `/metrics` answers from whichever process takes the request, so counters jump between processes and rates are wrong. The way out is one process per container, or the Prometheus client's multiprocess mode ([ADR 0010](../adr/0010-metrics-endpoint-prometheus.md)), which is not set up.

## Shutdown

`docker stop` lets running answers finish, with one process and with two. Checked on 2026-12-24 with the image's graceful-shutdown time (25 s): 8 answers of about 13 s each were streaming when the stop came 4 s in; all 8 finished, and the container exited with status 0 after 10 s. Rerun: `experiments/load/up.sh`, then `experiments/load/stop_check.sh 2`.

- **New requests during the wait are not served.** With two processes a new request hung until the client gave up (3 s), because the parent process keeps the port open while no process accepts. With one process the connection closed at once. A caller in front of the API needs a short connect or response timeout.
- **The container needs time to stop.** Docker kills a container 10 s after `stop` by default, which would cut longer answers. `compose.yaml` therefore gives the API 30 s (`stop_grace_period`). Keep it above `SHUTDOWN_DRAIN_TIMEOUT` plus 5 s; see [shutdown.md](shutdown.md).

## Several containers

The way to grow on a platform. Checked on 2026-12-24 with two containers behind HAProxy ([load test](../benchmarks/load-test.md), "API containers"); the app needs no code change. What it needs around it:

- **A patient health check.** A busy API can take over a second to answer `/readyz`. With a 1 s limit and two failures allowed, the load balancer took the only container out of service 7 times in one overloaded step and answered 1,991 requests with 503. With 5 s and three failures no check ran out of time any more. One busy container was still taken out once, because `/readyz` waited for a connection from the requests' full pool and answered 503 while the database was healthy. It now has a connection of its own, and two containers at 640 users failed no check ([load test](../benchmarks/load-test.md), "A health check with its own connection"). Being busy does not count as not ready: taking a busy container out sends its load to the others.
- **A retry on a failed connection.** A stopping container closes its port at once, so new requests are refused rather than told 503 by `/readyz`. Send them to another container, but retry only when the connection failed: a chat that has started must not be sent twice. With this, stopping one of two under load lost no request in four runs.
- **No buffering.** Answers are streamed. HAProxy needed `option http-no-delay`, or the first words came about 0.2 s late; nginx needs `proxy_buffering off`.
- **Time to stop.** At least 30 s, as above.
- **Connections.** The table above holds for containers too: at most five with the default pools, including the extra one a rolling update starts.
- **Metrics.** Scrape every container, not the load balancer. Prometheus can find them through DNS (`dns_sd_configs`) or the platform; the local `prometheus.yml` still names one address.
- **Chat limit.** Point every container at the same Redis (`REDIS_URL`), as above. The count is per signed-in user because behind a load balancer all requests come from the balancer's address.
- **Answer limit.** The same Redis also holds the one count of answers in progress (`ANSWER_LIMIT`), so adding containers does not send more to the model server.

Expect less than twice the load from two containers on one machine: about 1.5 times was measured on one laptop.
