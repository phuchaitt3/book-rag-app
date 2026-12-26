# 0018: The app starts as one fixed copy of each part on one server; a busy processor is the signal for more

**Status:** Accepted   **Date:** 2026-12-25
**Decided by:** agents (the owner still chooses the host and approves any spending, [#23](https://github.com/phuchaitt3/book-rag-app/issues/23))   **Confidence:** medium
**Issue:** [#512](https://github.com/phuchaitt3/book-rag-app/issues/512)   **Measurement notes:** [scaling.md](../benchmarks/scaling.md), [kubernetes.md](../benchmarks/kubernetes.md)

## Context

The first goal of this project is an app that grows without a redesign. Nothing is deployed, there is no real traffic, and no record says when to run more than one copy or where.

- **What one copy carries:** about 120 people chatting and 120 reading, on half a processor and with fake models (measured 2026-12-25). That is about 34,000 questions an hour (calculated from one question every 12.7 s each).
- **What the model side carries is far less today.** All copies share one limit of 4 answers in progress ([0015](0015-shared-limit-on-answers-in-progress.md)). At 2.7 s an answer about 19 people chatting fill it (calculated), so the model server is full long before a second copy would help.
- **The app needs more than an API:** a worker, Redis, a file store, and a Postgres with the `pg_textsearch` extension ([0012](0012-bm25-design-comparison.md)), which Neon does not offer. None of the free web plans we read runs a worker ([brief](../design/free-api-host.md)).

## Options considered

- **Fixed copies on one server, with Compose.** What runs today, so nothing new to learn or build. The server is paid for all day, and when it fails everything stops.
- **A managed platform that adds copies.** Better when load is uneven or one lost machine must not stop the app; nobody runs a cluster. Database, Redis and worker each need a place of their own, and the first request after a quiet time can be slow.
- **Kubernetes.** Better with many services, or with a scaling signal the platforms lack. The app runs on it unchanged (checked), but it takes about 1.1 GiB before the app starts and somebody has to look after it.

## Decision

The first deployment runs one fixed copy of each part on one server, with Compose, and adds no copies by itself. When more are needed, an API copy is added on processor use (target 60% of the copy's limit) and a worker on the number of waiting books. The step after one server is a managed platform, not Kubernetes.

## Why

- **More copies have nothing to do yet.** One copy carries more than the model side does, and there is no traffic yet.
- **Processor use for the API.** After a jump from 30 to 240 users both rules recovered within the 90 s limit in all three repeats. The processor rule used 12 to 35% fewer copy-minutes, and with long answers it stayed at one copy where the answers rule ran three that nobody needed. Four of the five managed platforms we read about offer it; Fly.io scales on metrics we would publish.
- **Waiting books for the worker.** The processor rule never added a worker, because a worker mostly waits for the embedder. The rule on waiting books read 100 books in 90 s instead of 215.
- **No Kubernetes.** The plan allowed it only for a needed signal that managed platforms lack, and there is none. Waiting books is built in on Azure Container Apps; elsewhere it takes a small part of our own.

The price of the processor rule is paid by readers: it reacts 15 to 30 s later than the answers rule. In the worst repeat 17% of the answers in the three minutes after the jump began after more than 1 s, against 6%.

## When to take the next step

| Step | When |
|---|---|
| A second and third fixed copy | The API copy uses more than 60% of its processor through a busy hour, **and** few questions are refused for lack of an answer place. If many are, the model side is the limit and a copy does not help |
| A managed platform with the processor rule | The peak needs three copies but lasts only part of the day (under 50% if a copy costs 1.5 times as much there, 25% if twice; calculated), **or** real users depend on the app and one lost server may no longer stop it |
| Kubernetes | A needed signal or a long enough stop time is missing on the platforms, or the model servers have to run in the same system |
| A sixth API copy (a fifth, if an update starts an extra one) | First raise the database's connection limit or make the connection pools smaller, see below |

The busy hour is our own judgement. The 60% is the target that was tested.

## Consequences

- Good: the deployment is the setup we already run and test, and every later step changes the configuration, not the code.
- Bad: a crash or an update of the only copy stops the app for some seconds and cuts off running answers. A killed copy was ready again after 4 to 6 s on Kubernetes; not measured on one server.
- Bad: when the server fails, everything stops until somebody restores it. Backups are part of the deployment ([#23](https://github.com/phuchaitt3/book-rag-app/issues/23)).
- **Five API copies are the most the database allows.** It accepts 97 connections. Five copies, a worker and the web app can open 87, six could open 103 (calculated). Copies and workers share this room. This question is opened again when a sixth copy is needed, not before.
- The limit of 4 answers belongs to Ollama on a laptop. With a vendor's model ([0013](0013-hosted-answer-model-first.md)) it has to be set again, and one copy's own limit then comes closer: it carries about 26 short answers at once, or 65 long ones.
- The app does not report its own processor use, so the host has to. Setting that up is part of the deployment, or the first trigger cannot be seen.
- More workers help only when the embedder can serve several requests at once. Ollama with default settings cannot, so there is one worker until the embedder's place is decided ([#187](https://github.com/phuchaitt3/book-rag-app/issues/187)).
- The brief on free hosts recommends Render for the API alone. That changes: the parts go together on one server. If #23 finds no server within its budget, the place is decided again; one copy and nothing automatic still holds.

## What the figures rest on

Fake models, one machine at a time, half a processor per copy. The choice of signal should hold elsewhere, because it follows from what each part spends its time on (our own judgement); the user counts will not. A first round of the jump test was set aside for a flaw in the simulated readers and chose no signal; the repeat decided by a rule written before it ran ([details](../benchmarks/scaling.md)).

## Change log

- 2026-12-25: accepted with the measurements ([#512](https://github.com/phuchaitt3/book-rag-app/issues/512)).
- 2026-12-25: five API copies fit the database's connection limit, not three: the upload queue moved to Redis and its connections to Postgres are gone ([0019](0019-celery-and-the-job-row-decides.md)). The decision is unchanged.
