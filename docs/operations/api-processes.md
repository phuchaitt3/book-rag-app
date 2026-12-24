# API processes per container

`WEB_CONCURRENCY` sets how many API processes run in one container. The default is 1, and it stays 1 wherever a platform can add containers: FastAPI, Cloud Run and Kubernetes all recommend one process per container and more containers for more load.

## When to raise it

Only when one machine with Docker Compose is all there is, and the API's CPU is the limit. Give the container about one CPU per process; without more CPU, more processes only add memory and connections.

Measured with fake models on one laptop ([load test](../benchmarks/load-test.md), "API processes: 1, 2 and 4"), one CPU per process. "Users" is that many people chatting plus as many reading.

| Processes | Users carried in both rounds | Most database connections possible |
|---|---|---|
| 1 | below 160 (160 passed in one round of two) | 43 |
| 2 | 160 | 62 |
| 3 | not measured | 81 |
| 4 | 320 | 100, over the limit of 97 |

## What changes with more than one

- **Database connections.** Each process has its own pools, up to 19 connections. The table adds the worker (19) and the web app (5). Postgres allows 97 to ordinary users by default, so three processes is the most with the default settings. Above that, raise `max_connections` or make the pools smaller first.
- **Chat limit.** Each process counts requests by itself, so `CHAT_RATE_LIMIT` lets through up to that many times the number of processes ([#399](https://github.com/phuchaitt3/book-rag-app/issues/399)). Fix that before real users reach more than one API process or container.
- **Metrics.** `/metrics` answers from whichever process takes the request, so counters jump between processes and rates are wrong. The way out is one process per container, or the Prometheus client's multiprocess mode ([ADR 0010](../adr/0010-metrics-endpoint-prometheus.md)), which is not set up.

## Shutdown

`docker stop` lets running answers finish, with one process and with two. Checked on 2026-12-24 with the image's graceful-shutdown time (25 s): 8 answers of about 13 s each were streaming when the stop came 4 s in; all 8 finished, and the container exited with status 0 after 10 s. Rerun: `experiments/load/up.sh`, then `experiments/load/stop_check.sh 2`.

- **New requests during the wait are not served.** With two processes a new request hung until the client gave up (3 s), because the parent process keeps the port open while no process accepts. With one process the connection closed at once. A caller in front of the API needs a short connect or response timeout.
- **The container needs time to stop.** Docker kills a container 10 s after `stop` by default, which would cut longer answers. `compose.yaml` therefore gives the API 30 s (`stop_grace_period`). Keep it above `SHUTDOWN_DRAIN_TIMEOUT` plus 5 s; see [shutdown.md](shutdown.md).
