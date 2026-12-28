# Load test: API with fake providers (#227)

**Status:** thresholds and ramp fixed before any run (section 2). Results are added below them; nothing above "Results" changes after a run.

## 1. Question and expected knee

Where does the API bend first when virtual users are added, on one machine, with the paid models faked? Expected first bottleneck (a guess, to be checked): the single uvicorn process (one event loop, one CPU) or the SQLAlchemy pool (default 5 + 10 overflow = 15 connections) for chat; the worker (Procrastinate runs one job at a time by default) for ingestion.

## 2. Fixed before the first run

**Why k6.** It runs from the `grafana/k6` image (no new dependency), has per-request timings, thresholds and a JSON summary. Its `http` module buffers a response, so it cannot read the first SSE event as it arrives. Chat is therefore judged by (a) `http_req_waiting` (time to the response headers; the API sends them when retrieval has finished and the stream starts, so this is retrieval plus queueing), (b) total duration, and (c) a check that the body ends with an `event: done`. Locust would not change this (it also buffers by default) and needs a Python dependency.

**Conditions (assumptions, not measurements).** Fake LLM: first token after 0.8 s, then 0.03 s per word, fixed 60-word reply (nominal stream 2.57 s). Fake question embedder: 0.05 s per call. Fake ingestion embedder: 0.3 s per batch of 32. No injected errors (this measures the API's own limits). The real figures come from a paid calibration run that #155 has not done; these are placeholders and the doc says so next to every number. Chat rate limit is switched off (`CHAT_RATE_LIMIT=0`), because the default 30 per minute per address would turn a test from one address into 429s; its effect is not tested. Containers: api 1 CPU / 768 MB, worker 1 CPU / 768 MB, db 2 CPU / 1 GB, one uvicorn process (the Dockerfile's command). Data is synthetic: generated Vietnamese-like PDFs, hashed fake embeddings.

**SLOs** (a step fails when any holds over its 60 s hold window):

| Scenario | Metric | Threshold |
|---|---|---|
| Chat | time to response start (`http_req_waiting`) p95 | <= 1.0 s |
| Chat | total duration p95 | <= 6.0 s (nominal 2.6 s + 3.4 s) |
| Chat | error rate (non-200, or no `event: done`) | <= 1% |
| Book list and read | duration p95 | <= 0.3 s |
| Book list and read | error rate | <= 1% |
| Upload | POST duration p95 | <= 3.0 s |
| Ingestion | upload to `succeeded` p95 | <= 90 s |
| Ingestion | failed jobs | 0 |

**Ramp, chat plus reads together.** Steps of virtual users: 5, 10, 20, 40, 80, 160, 320. At each step N chat users (ask, wait 10 s, ask again) and N reader users (list books, get one, wait 3 s) run together; 15 s ramp then 60 s hold, the 15 s ramp excluded from the numbers. A warm-up run at 5 users is discarded. Stop one step after the first step that breaks an SLO, or earlier if any container passes 90% of its memory limit. The saturation point is the highest step that passes; the break step is the next.

**Ramp, upload and ingestion.** Uploads of one 10-page synthetic PDF at a constant arrival rate of 0.1, 0.25, 0.5, 1, 2 per second, 60 s each, then wait up to 180 s for the queue to drain. Same stop rule.

**Recorded per step:** requests per second, p50/p95/p99, error rate, database pool wait (time inside `pool.connect`) and pool use, event-loop lag, and CPU and memory per container (`docker stats`, every 5 s).

**Not tested:** real model latency or quality, provider errors (429, 5xx, timeouts), the chat rate limit, more than one API process or machine, a managed database, real PDFs, a real network, long runs (each step is 60 s, so p99 rests on few samples at low steps).

### Amendment, 2026-12-23 (before the final run)

The partial runs on the task branch were on older code and were interrupted; they are discarded, and the whole ramp is run again. SLOs, steps, hold times and the stop rule are unchanged. What changed, because `main` changed or the scripts did not do what section 2 says:

- **Database image:** `infra/db` (pgvector plus pg_textsearch); keyword search is now BM25 ([ADR 0012](../adr/0012-bm25-design-comparison.md)).
- **`ENVIRONMENT=development`:** the API now refuses the test's `X-Dev-User` header otherwise. Token verification is therefore not in the measured path.
- **Abstaining off (`ABSTAIN_BELOW_FUSED=0`):** fake hashed embeddings score at random, and a "not found" reply skips the fake model. An abstained reply now counts as an error.
- **Script fixes:** the upload step waits up to 180 s for running ingestions (k6's default cut them after 30 s) and fails on a dropped arrival; the 15 s ramp is excluded by test time, not by each virtual user's setup time; the warm-up and the 90% memory stop are now in `ramp_chat.sh`; each upload step starts with an empty queue; the API's port is published on 127.0.0.1 only.

## Results (2026-12-23)

**In short.** Chat plus reads holds its SLOs up to **160 + 160 virtual users** and breaks at 320 + 320; the first bottleneck is the **one API process on one CPU** (confirmed by a contrast run; a larger connection pool did not help). Ingestion holds the pre-registered ramp up to its top step, 2 uploads/s; beyond the ramp it tops out at about **2 jobs/s**, because **one worker runs one job at a time** (confirmed: two workers gave twice the throughput). Every figure rests on the placeholder fake latencies of section 2.

**Machine.** One Windows 11 laptop (16 GB), "middle" power mode: processor limited to 3.0 GHz (read with `powercfg`), GPU clock capped (GPU not used). Docker 29.10.1, WSL 2 VM with 12 logical CPUs and 3.8 GiB. k6 v2.4.0 ran in a container on the same machine. Code: `main` at `f4d7399`, plus the files in [`experiments/load/`](../../experiments/load/). Raw output: [`experiments/load/results/`](../../experiments/load/results/).

**Rerun.** Start the stack with the command at the top of [`compose.yaml`](../../experiments/load/compose.yaml), then in `experiments/load/`: `uv run --frozen python setup_data.py`, `./ramp_chat.sh`, `./ramp_upload.sh`; one extra step is `./run_step.sh upload 8`. Contrast runs start a fresh stack with `LOAD_POOL_SIZE=15 LOAD_MAX_OVERFLOW=30`, with `LOAD_API_WORKERS=2 LOAD_API_CPUS=2`, or with `up --scale worker=2` (see the race below), then run `./run_step.sh chat 320 <name>` or `upload 8 <name>`.

### Chat plus reads (pre-registered ramp)

Times over the 60 s hold. "Start" is the time to response start, "total" the whole streamed answer, "reads" the list and get of a book. No request failed at any step (0 errors, no abstained reply).

| Users (chat + readers) | All req/s | Start p50 / p95 / p99 (s) | Total p50 / p95 / p99 (s) | Reads p50 / p95 / p99 (ms) | Pool wait p95 (ms) | Pool in use, max of 15 | Loop lag p95 (ms) | API CPU median / max (%) | DB CPU median / max (%) | k6 CPU max (%) | Verdict |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 5 | 2.9 | 0.07 / 0.10 / 0.10 | 2.70 / 2.72 / 2.72 | 8 / 21 / 27 | 5 | 3 | 1 | 2 / 10 | 1 / 13 | 4 | pass |
| 10 | 5.9 | 0.07 / 0.09 / 0.10 | 2.69 / 2.72 / 2.72 | 7 / 17 / 26 | 4 | 3 | 1 | 7 / 10 | 1 / 14 | 6 | pass |
| 20 | 11.7 | 0.07 / 0.08 / 0.09 | 2.68 / 2.70 / 2.71 | 6 / 13 / 23 | 4 | 2 | 1 | 8 / 17 | 2 / 13 | 6 | pass |
| 40 | 23.5 | 0.08 / 0.09 / 0.10 | 2.69 / 2.72 / 2.76 | 7 / 21 / 28 | 6 | 6 | 1 | 19 / 28 | 8 / 17 | 9 | pass |
| 80 | 46.9 | 0.07 / 0.09 / 0.13 | 2.69 / 2.74 / 2.75 | 6 / 20 / 33 | 6 | 6 | 1 | 35 / 51 | 15 / 19 | 17 | pass |
| **160** | 92.7 | 0.10 / 0.37 / 0.42 | 2.79 / 3.25 / 3.33 | 13 / 119 / 168 | 47 | 15 | 9 | 57 / 97 | 18 / 74 | 23 | **pass (saturation point)** |
| 320 | 129.0 | 2.36 / 5.85 / 8.14 | 5.69 / 8.95 / 11.48 | 140 / 3112 / 5093 | 3221 | 15 | 22 | 95 / 97 | 17 / 43 | 45 | **break** (start, total, reads) |

"All req/s" counts the whole 75 s step, ramp included, as do the pool and loop-lag figures. CPU is `docker stats`, one sample about every 6 s; 100% is one CPU. No container passed 90% of its memory limit: the API peaked at 19% of 768 MB, the database at 21% of 1 GB, k6 at 43% of 512 MB.

**First bottleneck: the API process (confirmed).** At 320 it sits at its one-CPU limit while the database uses well under its two. The pool is also full (15 of 15 in use, waits of seconds), so two contrast runs changed one limit each, on a fresh stack, at 320 users:

| Run at 320 users | All req/s | Start p95 (s) | Total p95 (s) | Reads p95 (s) | Pool wait p95 (ms) |
|---|---|---|---|---|---|
| Ramp step | 129.0 | 5.85 | 8.95 | 3.11 | 3221 |
| Same settings, repeated | 124.6 | 7.24 | 10.53 | 3.67 | 3697 |
| Pool 45 connections instead of 15 | 119.5 | 9.58 | 14.23 | 3.91 | 4013 |
| 2 API processes on 2 CPUs | 170.1 | 2.12 | 5.05 | 1.04 | 516 |

A pool three times larger did not help (all 45 connections were in use and the times were worse), so the full pool is a result of the slow process, not the cause. A second process and CPU cut start p95 to about a third and brought total back inside its SLO. Start and reads still miss theirs at 320, with both CPUs full (197%); that run also had twice the pool (15 per process), and its pool and loop-lag figures come from one of the two processes. The two runs with the same settings differ by about 25% in start p95, so read smaller differences as noise. Whether more CPU alone (still one process) would help was not tested.

### Upload and ingestion

One 10-page PDF (20 chunks, one embedding batch) per upload, 60 s of arrivals, then drain. "Ingest" is upload to `succeeded`, seen by polling every 2 s, so it cannot read below about 2 s. No upload or job failed.

| Uploads/s | Uploads | Jobs done per s | POST p50 / p95 / p99 (ms) | Ingest p50 / p95 / p99 (s) | API CPU max (%) | Worker CPU max (%) | Verdict |
|---|---|---|---|---|---|---|---|
| 0.1 | 7 | 0.11 | 50 / 117 / 130 | 2.1 / 2.2 / 2.2 | 5 | 4 | pass |
| 0.25 | 15 | 0.25 | 49 / 71 / 79 | 2.1 / 2.1 / 2.1 | 3 | 7 | pass |
| 0.5 | 31 | 0.50 | 50 / 74 / 79 | 2.1 / 2.1 / 2.1 | 4 | 7 | pass |
| 1 | 61 | 0.98 | 48 / 67 / 88 | 2.1 / 2.1 / 2.1 | 5 | 10 | pass |
| 2 | 120 | 1.95 | 33 / 63 / 98 | 2.0 / 2.1 / 2.1 | 5 | 15 | pass (top of the pre-registered ramp) |
| 4 (extra) | 240 | 2.03 | 35 / 71 / 81 | 30.1 / 54.3 / 56.3 | 30 | 15 | pass, but the queue grows |
| 8 (extra) | 481 | 2.04 | 37 / 357 / 1480 | 89.7 / 166.1 / 172.8 | 97 | 19 | **break** (ingest p95 over 90 s) |
| 8, two workers (contrast) | 481 | 4.07 | 34 / 59 / 74 | 28.2 / 54.3 / 56.3 | 60 | 16 each | pass |

The pre-registered ramp did not reach the limit, so 4 and 8 uploads/s were added **after** seeing that; they are exploratory, not part of the plan. For them k6 starts all its virtual users up front: with the ramp's setting it could not create them fast enough and dropped arrivals, and those first two runs are discarded.

**First bottleneck: the worker's one job at a time (confirmed).** Completion stays at 2.04 jobs/s while offered load doubles, with the worker's CPU near idle: a job takes 0.47 s at the median (Procrastinate's event times), of which 0.3 s is the fake embedding wait. Two workers gave 4.07 jobs/s. The capacity number therefore follows directly from the placeholder latency; the shape (one job at a time, waiting on the embedder) does not.

At 8/s the API also reached its CPU limit: about 500 clients were polling job status every 2 s. So the POST tail and pool figures of that row include the test's own polling.

**Found on the way:** two workers started together on an empty database race in `python -m book_rag_worker init`; one exits with `UniqueViolation` on `procrastinate_job_status`. The two-worker run started it again before the load.

### Limits

- k6, the services and the database share one laptop. k6 stayed below half a CPU at the break step (55% with two API processes) and the VM had spare CPUs, so neither looks like the limit, but they are not isolated, and a 3.0 GHz cap applied.
- Fake latencies are placeholders; no provider errors, no rate limit, no real network, no sign-in token checks, synthetic PDFs and hashed embeddings, 10 books of 30 pages (600 chunks).
- Steps are 60 s and were run once, apart from the repeat above; p99 rests on few samples at the low steps. Nothing about long runs, memory growth or a managed database.
- Pool waits are those of the API's SQLAlchemy pool; the queue library's own connections were not sampled.

## API processes: 1, 2 and 4 (#466)

### Fixed before the runs (2026-12-24)

**Question.** What can one API process carry, does adding processes keep helping, and what runs out next?

**Setup.** The stack, data and SLOs of section 2, except: the process count is set with `WEB_CONCURRENCY`, the setting the product now has; the API gets one CPU per process and 1536 MB in every configuration (four processes would not fit in 768 MB); k6 gets 1 GB; one seeded database serves all configurations, and only the API container is replaced between them. Before each configuration a warm-up (40 + 40 users, 15 s hold) is discarded. Steps of 160, 320 and 640 users, two rounds, the second in reverse order (4, 2, 1) so that drift does not favour one side. Same power mode as the first test. Database connections are read from `pg_stat_activity` every 5 s.

**Criteria.**

1. *Capacity* of a configuration: the highest step that passes every chat and read SLO in **both** rounds. A step that passes once is reported as "on the edge", not as capacity.
2. *More processes keep helping* from N to 2N when, at the lowest step that N fails, requests per second rise by at least 25% or start p95 falls by at least 25%, in both rounds (two identical runs in the first test differed by about 25%, so less is noise).
3. *Connections*: a count is acceptable when the measured peak **and** the worst case (every pool full: API processes, worker and web app) stay under the database's limit for ordinary users (`max_connections` minus the reserved ones), and no request fails for lack of a connection.
4. *Next bottleneck*: named only if a container is at 90% or more of its CPU limit at the failing step; otherwise "not found".
5. The default stays one process per container, whatever the result (decided beforehand, from FastAPI's, Cloud Run's and Kubernetes' documentation: the platform adds copies). The runs decide what the documentation says about raising it.

**Expected.** One process: 160, as before. Two: 320 is missed narrowly. Four: 320 passes; 640 fails, with the database or the connection total as the next limit.

### Results (2026-12-24)

**In short.** More processes keep helping up to four. Two carry 160 + 160 users and four carry 320 + 320, in both rounds; one is on the edge at 160 and two are on the edge at 320. At 640 every count fails, and with four the API's CPU is still the limit, not the database. Four processes are not acceptable with the default pools, because their worst case needs more connections than the database allows. The default stays one process per container.

Same laptop and mode as the first test: processor limited to 3.0 GHz, GPU clock capped at 1500 MHz (GPU not used). Code: this branch at `0155ae8`. Rerun: `up.sh`, then `processes_chat.sh r1 1 2 4` and `processes_chat.sh r2 4 2 1`. Times are p95 over the 60 s hold; CPU is per container, 100% is one CPU; the API's limit is 100% per process, the database's 200%.

| Processes | Users (chat + readers, each) | Round | All req/s | Start p95 (s) | Total p95 (s) | Reads p95 (ms) | Chat errors (%) | API CPU median / max (%) | DB CPU median / max (%) | Connections, max | Verdict |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 160 | 1 | 87.5 | 1.78 | 4.54 | 723 | 0.0 | 55 / 88 | 17 / 52 | 25 | **break** (start, reads) |
| 1 | 160 | 2 | 93.3 | 0.31 | 3.07 | 90 | 0.0 | 66 / 93 | 19 / 61 | 25 | pass |
| 1 | 320 | 1 | 132.9 | 5.33 | 8.55 | 2923 | 0.0 | 95 / 96 | 18 / 41 | 25 | **break** (start, total, reads) |
| 1 | 320 | 2 | 129.4 | 5.56 | 8.82 | 2988 | 0.0 | 96 / 97 | 17 / 32 | 25 | **break** (start, total, reads) |
| 1 | 640 | 1 | 102.9 | 22.73 | 25.80 | 18193 | 15.7 | 95 / 98 | 20 / 46 | 25 | **break** (start, total, reads, errors) |
| 1 | 640 | 2 | 110.8 | 23.16 | 26.14 | 16771 | 12.9 | 95 / 98 | 25 / 43 | 25 | **break** (start, total, reads, errors) |
| 2 | 160 | 1 | 93.4 | 0.66 | 3.60 | 104 | 0.0 | 66 / 87 | 13 / 38 | 44 | pass |
| 2 | 160 | 2 | 94.1 | 0.09 | 2.74 | 20 | 0.0 | 71 / 82 | 13 / 36 | 24 | pass |
| 2 | 320 | 1 | 179.8 | 0.97 | 4.10 | 301 | 0.0 | 123 / 197 | 42 / 105 | 44 | **break** (reads) |
| 2 | 320 | 2 | 182.1 | 0.70 | 3.69 | 213 | 0.0 | 138 / 192 | 50 / 114 | 44 | pass |
| 2 | 640 | 1 | 206.4 | 11.50 | 14.85 | 6272 | 0.0 | 192 / 194 | 47 / 63 | 44 | **break** (start, total, reads) |
| 2 | 640 | 2 | 229.2 | 9.39 | 12.81 | 4673 | 0.1 | 190 / 193 | 36 / 55 | 44 | **break** (start, total, reads) |
| 4 | 160 | 1 | 94.1 | 0.08 | 2.75 | 17 | 0.0 | 68 / 92 | 14 / 27 | 39 | pass |
| 4 | 160 | 2 | 94.0 | 0.08 | 2.72 | 15 | 0.0 | 70 / 94 | 15 / 29 | 42 | pass |
| 4 | 320 | 1 | 185.5 | 0.46 | 3.22 | 162 | 0.0 | 155 / 275 | 37 / 196 | 65 | pass |
| 4 | 320 | 2 | 185.5 | 0.36 | 3.35 | 133 | 0.0 | 153 / 256 | 42 / 205 | 75 | pass |
| 4 | 640 | 1 | 270.7 | 6.40 | 10.27 | 3017 | 0.0 | 393 / 402 | 98 / 143 | 82 | **break** (start, total, reads) |
| 4 | 640 | 2 | 286.6 | 4.43 | 8.37 | 2128 | 0.0 | 389 / 404 | 81 / 165 | 82 | **break** (start, total, reads) |

**Against the criteria.**

1. *Capacity.* One process: none of these steps passed in both rounds; 160 is "on the edge" (failed in round 1, passed in round 2 and in the first test). Two: 160, with 320 on the edge (round 1 missed the reads limit by about 1 ms). Four: 320.
2. *More processes keep helping:* yes, both times. From one to two at 320 users, requests per second rise by 35% and 41% and start p95 falls by over 80%. From two to four at 640, requests per second rise by 31% and 25%, and start p95 falls by 44% and 53%. The gain is less than proportional: four processes handle about 2.0 to 2.2 times the requests of one at its 320-user step.
3. *Connections.* The database allows 97 to ordinary users (100, minus 3 reserved). Each API process opened up to 19 (15 + 4), as read in the code. The worst case is 19 per API process, 19 for the worker and 5 for the web app: 43, 62, 81 and 100 for one to four processes. So up to three are acceptable by this sum and **four are not**, although the measured peak was 82 (the web app was not running and the worker was idle) and no request failed for lack of a connection with four. Three were not load-tested.
4. *Next bottleneck:* the API's CPU, again. At 640 users the four processes sit at 97 to 98% of their four CPUs; the database's median stays at or under half of its two.

**Expected and found.** One process was weaker than expected (160 only on the edge). For four at 640, the expected limit was the database or the connections; it was the API's CPU.

**Limits of these runs.**

- Round 1 may have been disturbed: the laptop was also used for light work (searches in files, a few GitHub commands, one set of code checks at about 10:00, near the end of the one-process 640 step or in the two-process warm-up). The two rounds disagree most at one process with 160 users and two with 160, both in round 1. They are reported as measured.
- With one process at 640 users, 13 to 16% of chats failed: the search ran out of time waiting for a connection from the full pool.
- What to do with these numbers: [api-processes.md](../operations/api-processes.md), which also has the shutdown check.
- These are processes in one container, without a load balancer. Several containers are #472. The limits of the first test apply too.

## API containers: 1 and 2 behind a load balancer (#472)

### Fixed before the runs (2026-12-24)

**Question.** Do two API containers behind a load balancer carry about twice the load of one, and can one be stopped without cutting off answers? One process per container stays the default whatever the result.

**Setup.** As for "API processes" above (same laptop, power mode, data, SLOs, 1536 MB per API container, k6 1 GB, warm-up, 60 s hold), except: each API container runs one process on one CPU, and all requests go through a load balancer with one CPU and 256 MB, also with one container, so its cost is in both sides. Steps: 160 and 320 users with one container; 160, 320 and 640 with two. Two rounds, the second in reverse order of container count. Nothing else runs on the laptop.

**Load balancer: HAProxy 3.2, in this test stack only.** It checks `/readyz` itself every second, passes a response on as it arrives, finds containers through Docker's DNS, and can send a request to another container when a connection fails. nginx's free version has no active health checks and buffers responses unless told not to. Traefik and Caddy would also do; HAProxy needs no access to the Docker socket and its retry rule is explicit. A hosting platform usually brings its own.

**Criteria.**

1. *Capacity*: the highest step that passes every chat and read SLO in **both** rounds, as above.
2. *About twice*: two containers at 640 users against one at 320 (the same users per container, both expected past their limit) handle at least 1.8 times the requests per second, in both rounds. From 1.5 to 1.8 is reported as "more, but not twice".
3. *Against two processes in one container* (the runs above, not repeated): a difference under 25% in requests per second or start p95 counts as none.
4. *Streaming*: in 10 of 10 answers through the load balancer the first word arrives at least 1.5 s before the last (59 gaps of 0.03 s make 1.77 s).
5. *Stopping one of two* under 80 + 80 users, which one container carries: no failed chat or read in the whole run, the container exits with status 0, and every latency SLO holds. Two runs, a different container each time. The container is started again 10 s later and must get new chats.
6. *Connections*: as criterion 3 above.
7. *Load balancer*: under 90% of its CPU at every step, otherwise the step says nothing about the API.
8. *Metrics*: chats counted by each container's own `/metrics` are within 10% of an equal split.

**Expected.** One container: 160 on the edge. Two: 160 passes, 320 on the edge, and 1.6 to 1.7 times the requests at 640 (two processes gave that), so criterion 2 is narrowly missed. On a stop, new requests do not see the 503 from `/readyz`: the API closes its port first (#466), so the switch rests on the retry.

**Changed after the smoke test, before the first measured run.** The streaming check showed the load balancer holding the first words back for about 0.2 s (longest gap 216 to 220 ms, 32 ms without it), so `option http-no-delay` was added. The check now runs inside the stack, because Windows port forwarding added about 2 s. No criterion changed.

**Amendment after rounds 1 and 2, before rounds 3 and 4.** In rounds 1 and 2 the overloaded steps had errors the API did not make. A repeat of one container at 320 users with the log kept showed why: `/readyz` took longer than the 1 s the load balancer allowed, so it took the only container out of service 7 times in one step and answered 1,991 requests with 503 itself. Fast 503s also raise the requests per second, so criterion 2 cannot be judged from those rounds. The check now allows 5 s and three failures (`inter 2s fall 3`, `timeout check 5s`). All steps and both stop runs are repeated as rounds 3 and 4; rounds 1 and 2 are reported too. The criteria are unchanged, except that requests per second in criterion 2 counts only requests that succeeded.

### Results (2026-12-24)

**In short.** Two containers do **not** carry twice the load of one on this laptop: about 1.5 times the requests per second, and 160 + 160 users is the highest step both pass (two miss 320 + 320 narrowly). One of the two can be stopped under load without losing a request. A load balancer's health check must be patient, or it takes a busy container out of service.

Same laptop and mode as above: middle mode, GPU clock capped at 1500 MHz (GPU not used). Code: rounds 1 and 2 at `f3c3a5c`, 3 and 4 at `f19933b`. Rerun: `up.sh`, `containers_chat.sh r3 1 2`, `containers_chat.sh r4 2 1`, `stop_one.sh 1 stop-3`, `stop_one.sh 2 stop-4`. Columns as in the table above; requests per second count only those that succeeded; API CPU is the sum over containers (100% each), the load balancer's limit is 100%. Rounds 1 and 2 used the impatient health check (see the amendment); **rounds 3 and 4 decide**.

| Containers | Users (chat + readers, each) | Round | OK req/s | Start p95 (s) | Total p95 (s) | Reads p95 (ms) | Chat errors (%) | API CPU median / max (%) | DB CPU median / max (%) | LB CPU median / max (%) | Connections, max | Verdict |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 160 | 1 | 93.0 | 0.33 | 3.10 | 100 | 0.0 | 62 / 94 | 24 / 68 | 10 / 18 | 25 | pass |
| 1 | 160 | 2 | 92.5 | 0.70 | 3.47 | 128 | 0.0 | 70 / 93 | 23 / 49 | 11 / 16 | 25 | pass |
| 1 | 160 | 3 | 92.7 | 0.35 | 3.13 | 126 | 0.0 | 60 / 94 | 21 / 49 | 10 / 17 | 25 | pass |
| 1 | 160 | 4 | 92.7 | 0.38 | 3.23 | 123 | 0.0 | 66 / 93 | 25 / 79 | 10 / 16 | 25 | pass |
| 1 | 320 | 1 | 123.1 | 5.65 | 8.71 | 2192 | 14.9 | 95 / 97 | 23 / 44 | 12 / 20 | 25 | **break** (start, total, reads, errors) |
| 1 | 320 | 2 | 126.5 | 5.94 | 9.27 | 2507 | 7.1 | 95 / 96 | 22 / 33 | 15 / 28 | 25 | **break** (start, total, reads, errors) |
| 1 | 320 | 3 | 130.0 | 6.37 | 9.67 | 3069 | 0.0 | 95 / 96 | 20 / 37 | 15 / 18 | 25 | **break** (start, total, reads) |
| 1 | 320 | 4 | 130.2 | 7.10 | 10.22 | 2980 | 0.0 | 95 / 96 | 19 / 41 | 14 / 18 | 25 | **break** (start, total, reads) |
| 2 | 160 | 1 | 94.1 | 0.10 | 2.75 | 18 | 0.0 | 67 / 100 | 13 / 30 | 11 / 19 | 24 | pass |
| 2 | 160 | 2 | 94.1 | 0.09 | 2.74 | 16 | 0.0 | 69 / 90 | 13 / 32 | 11 / 18 | 24 | pass |
| 2 | 160 | 3 | 94.1 | 0.09 | 2.74 | 15 | 0.0 | 68 / 88 | 14 / 39 | 11 / 19 | 25 | pass |
| 2 | 160 | 4 | 93.9 | 0.09 | 2.75 | 17 | 0.0 | 68 / 95 | 12 / 27 | 11 / 18 | 24 | pass |
| 2 | 320 | 1 | 178.5 | 1.22 | 4.49 | 337 | 0.0 | 157 / 195 | 42 / 80 | 23 / 35 | 44 | **break** (start, reads) |
| 2 | 320 | 2 | 178.7 | 1.17 | 4.57 | 327 | 0.0 | 125 / 192 | 39 / 122 | 22 / 35 | 44 | **break** (start, reads) |
| 2 | 320 | 3 | 177.9 | 1.17 | 4.38 | 377 | 0.0 | 141 / 196 | 49 / 91 | 22 / 36 | 44 | **break** (start, reads) |
| 2 | 320 | 4 | 178.7 | 1.09 | 4.38 | 366 | 0.0 | 132 / 196 | 43 / 92 | 21 / 37 | 44 | **break** (start, reads) |
| 2 | 640 | 1 | 187.1 | 13.58 | 17.22 | 7025 | 0.3 | 190 / 195 | 39 / 79 | 29 / 40 | 44 | **break** (start, total, reads) |
| 2 | 640 | 2 | 187.0 | 11.46 | 14.92 | 5380 | 8.4 | 191 / 194 | 49 / 66 | 28 / 44 | 44 | **break** (start, total, reads, errors) |
| 2 | 640 | 3 | 191.1 | 14.90 | 18.45 | 6943 | 0.3 | 191 / 196 | 45 / 53 | 30 / 40 | 44 | **break** (start, total, reads) |
| 2 | 640 | 4 | 194.2 | 15.34 | 18.89 | 6963 | 0.3 | 191 / 194 | 34 / 46 | 29 / 38 | 44 | **break** (start, total, reads) |

**Against the criteria.**

1. *Capacity.* One container: 160 (passed in all four rounds). Two: 160. At 320 two containers miss the start limit by 9 to 17% and the reads limit by 22 to 26% in rounds 3 and 4.
2. *About twice:* **no.** Two at 640 users handle 1.47 and 1.49 times the requests of one at 320 (1.52 and 1.48 in rounds 1 and 2), under the 1.8 set, and under the 1.5 for "more, but not twice".
3. *Against two processes in one container:* requests per second are the same within 25% (178 and 179 against 180 and 182 at 320 users). Start p95 is worse: 1.17 and 1.09 s against 0.97 and 0.70 s at 320, and 14.9 and 15.3 s against 11.5 and 9.4 s at 640, about 35% and 45% on average. The two sets ran about two hours apart and only this one has a load balancer in the path, so the cause is not isolated.
4. *Streaming:* pass, 10 of 10 answers; the first word came 1.8 s before the last, longest gap 33 ms.
5. *Stopping one of two:* pass, in all four runs (two per health check setting): no failed request out of about 4,100 per run, exit status 0, all latency limits held, and the restarted container got new chats. As expected, the load balancer never saw the 503 from `/readyz`: the port was already closed, and its checks reported "connection refused". The retry on a failed connection is what keeps new requests safe.
6. *Connections:* at most 44 measured. The worst case is 62 for two containers, 81 for three and 100 for four, against 97 allowed: three containers at most with the default pools, counting an extra one a rolling update starts.
7. *Load balancer:* at most 44% of its CPU. It was not the limit.
8. *Metrics:* pass, each container answered 49 to 51% of the chats.

**The patient health check helped but did not end removals.** In rounds 3 and 4 no check timed out. In round 3 one of the two containers was still taken out once: `/readyz` answered 503 twice after about 3 s each, although the database was healthy. Its check waits for a connection from the pool the requests use, so a full pool is the likely cause (from the code, not confirmed; [#477](https://github.com/phuchaitt3/book-rag-app/issues/477)). This was at or before the 640-user step, which had 0.3% chat errors in both rounds.

**Why not twice?** Not found. At 640 users both API containers sit at their CPU limit (191 of 200%) while the database and the load balancer do not, so the API's CPU is still what runs out, but each container gets less done than one alone. Everything, k6 included, shares one laptop's processor, which may make each CPU slower when more are busy (hypothesis, not tested). A run on separate machines would tell.

**The 160-user doubt from #466.** One process failed at 160 users in one of two rounds there and passed four of four here, which supports the guess that the round was disturbed.

**Limits.** One laptop, fake models, 60 s per step, two deciding rounds. Four containers, a rolling update and a platform's own load balancer were not tested.

## A health check with its own connection (#477)

### Fixed before the runs (2026-12-24)

**Question.** Do two busy API containers stay in service once `/readyz` no longer waits for one of the requests' database connections?

**Setup.** The stack of the section above, two containers at 640 users (640 chatting, 640 reading), 15 s ramp and 60 s hold, on the desktop PC, which gives Docker 4 processors where the laptop gave 12. The containers may use more than 4 together, so speeds here are not comparable with the laptop's; only the health check is judged. Order: code before the fix (`3181a7d`), after, after, before.

**Criterion.** With the fix, the load balancer takes no container out of service and `/readyz` answers no 503, in both runs. If the runs before the fix show no 503 either, or checks run out of time (5 s) in the runs with the fix, this machine cannot tell and the runs are repeated on the laptop.

### Results (2026-12-24)

**In short.** Criterion met. With its own connection the health check never failed, on a machine where the old one failed 3 and 8 times in a run.

| Run | Code | `/readyz` answers of 503 | Slowest check under load | Taken out of service | OK req/s | Wait for a request connection, p95 (s) | Connections, max |
|---|---|---|---|---|---|---|---|
| 1 | before | 3 | 3.1 s | no (one miss in a row, three are needed) | 246.8 | 3.4 | 44 |
| 2 | after | 0 | 0.05 s | no | 224.1 | 4.6 | 46 |
| 3 | after | 0 | under 0.01 s | no | 193.9 | 6.0 | 46 |
| 4 | before | 8 | 3.7 s | no (two misses in a row) | 201.7 | 5.5 | 44 |

- **Cause confirmed.** All 15 request connections of a process were in use in every run. The old check failed after its 3 s limit, the time it waits for a connection. A test with a full pool and a healthy database (`test_health.py`) fails on the old code and passes on the new.
- **Load itself is unchanged.** All four runs miss the latency limits (chat start p95 7 to 12 s), as on the laptop. Requests per second fell over the first three runs whichever code ran, so they say nothing about the fix.
- **Limits.** In these runs the old code came within one miss of losing a container but did not lose one; on the laptop it did, once. Not repeated on the laptop.

Machine: desktop PC, Intel i3-8100 (4 cores, all given to Docker), 8.3 GB for Docker, graphics card not used. Rerun one side: `up.sh`, then `STEPS=640 containers_chat.sh <name> 2`. Raw files: `experiments/load/results/*-477-*`.

## Jobs per worker against more workers (#467)

> **2026-12-25: the queue has changed since.** It moved from Postgres to Redis, and each job now has a process of its own ([ADR 0019](../adr/0019-celery-and-the-job-row-decides.md)). The figures for memory, connections and stopping below describe the old queue; the new ones, from the same program on another machine, are on [the operations page](../operations/worker-concurrency.md). The choice of one job per worker is unchanged, because it follows from the embedder.

### Fixed before the runs (2026-12-24)

**Question.** One worker finishes about 2 small PDFs per second because it runs one job at a time and mostly waits. Is it better to let one worker run several jobs (`WORKER_CONCURRENCY`) or to run more workers, and where does each stop helping?

**Setup.** The stack of section 2 with the fake ingestion embedder (0.3 s per batch, any number at once). Each worker has 1 CPU and 768 MB. Configurations are written workers x jobs per worker: 1x1, 1x2, 1x4, 1x8, 2x1, 4x1 and 2x4. PDF reading takes turns inside a worker (PDFium is not thread-safe). The books and queue tables are emptied before every run, so no configuration inherits a larger index; the first test had 10 seeded books. Middle mode, nothing else running on the laptop, one run after another.

**Runs.**

- *Drain* (capacity): 300 uploads of the 10-page PDF wait in the queue, then the workers start. The rate is taken between 20% and 80% of the completions. All seven configurations, two rounds, the second in reverse order.
- *Upload steps 4 and 8* per second, as in the first test, for 1x1, 1x4 and 4x1, two rounds, the second in reverse order.
- *Big books* (memory): eight 500-page PDFs at once, for 1x1, 1x4 and 1x8, one round.
- *Real model*: Ollama with bge-m3 on this laptop's GPU, default server settings, 1, 2, 4 and 8 requests of 20 chunks in flight, 12 s each, up and then down.
- *Stop and kill*: one worker with four running jobs gets SIGTERM, then in a second run SIGKILL followed by the stuck-job sweep.

**Criteria.**

1. *Helps:* doubling the jobs per worker, or the workers, helps when the drain rate rises by at least 25% in both rounds. "Equal" means within 25%.
2. *Upload steps* pass with ingest p95 at most 90 s, POST p95 at most 3 s, no failed job and no dropped upload, in both rounds.
3. *Connections:* the measured peak per worker, and the worst case for the whole stack (19 for the API, 5 for the web app, every worker's pools full), stay at or under 97.
4. *Memory:* no worker is killed for memory, and the peak stays under 90% of 768 MB with big books.
5. *Stop:* on SIGTERM the worker exits 0 within 30 s, all four jobs return to the queue, and each then succeeds once, without duplicate or missing chunks. *Kill:* the sweep fails exactly the four abandoned jobs and none of the four live ones.
6. *Next bottleneck:* named only if a container is at 90% or more of its CPU limit.
7. *Default for `WORKER_CONCURRENCY`:* the largest tested number of jobs up to which every doubling helps **both** in the drain and with the real model, and which passes 4 and 5. If the real model gains nothing from two requests at once, the default stays 1.

More containers stay the way to grow whatever the result (decided beforehand, as for the API); the runs decide what one worker should do before another is added.

**Expected.** 1x4 and 4x1 finish about the same, near 8 per second. 1x8 gains little over 1x4, because the worker's CPU runs out. The real model gains little from requests in parallel.

### Results (2026-12-24)

**In short.** With an embedder that never gets busy, more jobs in one worker help as much as more workers, up to the 8 tested. With the real bge-m3 on one Ollama server they help **nothing**: the graphics card is already full with one request. So `WORKER_CONCURRENCY` **stays 1**, and is worth raising only with an embedding service that answers several requests at once.

**Drain** (300 waiting uploads, fake embedder; round 1 / round 2). CPU and memory are per worker.

| Workers x jobs | Jobs/s | Against 1x1 | Worker CPU, median (limit 100%) | Database CPU, median (limit 200%) | Memory, highest | Connections per worker, highest |
|---|---|---|---|---|---|---|
| 1x1 | 2.10 / 2.08 | 1 | 13 / 13% | 33 / 34% | 105 MB | 6 |
| 1x2 | 4.00 / 3.96 | 1.9 | 26 / 26% | 46 / 46% | 110 MB | 7 |
| 1x4 | 7.00 / 7.10 | 3.4 | 49 / 50% | 69 / 71% | 118 MB | 9 |
| 1x8 | 12.69 / 12.00 | 5.9 | 88 / 88% | 104 / 93% | 121 MB | 11 |
| 2x1 | 4.10 / 4.14 | 2.0 | 14 / 14% | 46 / 48% | 113 MB | 6 |
| 4x1 | 7.80 / 7.99 | 3.8 | 14 / 15% | 75 / 72% | 108 MB | 6 |
| 2x4 | 13.63 / 13.59 | 6.5 | 51 / 53% | 112 / 126% | 114 MB | 9 |

All 4,200 jobs succeeded, none was retried.

**Upload steps** (60 s each, round 1 / round 2). No job failed and no upload was dropped; POST p95 was at most 125 ms.

| Workers x jobs | Ingest p95 at 4/s | Ingest p95 at 8/s |
|---|---|---|
| 1x1 | 52 / 52 s, pass | 161 / 161 s, **fail** (limit 90 s) |
| 1x4 | 2.1 / 2.1 s, pass | 4.1 / 6.1 s, pass |
| 4x1 | 2.1 / 2.1 s, pass | 2.1 / 2.0 s, pass |

k6 asks for the status every 2 s, so 2 s is the smallest value it can show. 1x4 passes at 8/s only because the step is short: it finishes about 7 per second, so its queue grows slowly and a longer step would fail (calculated from the drain, not run).

**Big books** (eight 500-page PDFs, one round): the worker's highest memory was 127 MB (1x1), 168 MB (1x4) and 207 MB (1x8), of 768 MB. None was killed.

**Real model** (Ollama 0.40.17, bge-m3 on a GTX 1660 Ti, default server settings, 20 chunks per request; up and down gave the same):

| Requests in flight | Requests/s | Seconds per request, median |
|---|---|---|
| 1 | 0.15 | 6.6 |
| 2 | 0.15 | 12.9 |
| 4 | 0.15 | 19.4 |
| 8 | 0.15 | 32.4 |

Ollama loaded the model with one slot, so it embeds one text at a time and the other requests wait. One request alone kept the card 98% busy. The levels hold only 2 to 9 requests each, but the rate did not move between them.

**Against the criteria.**

1. *Helps:* pass for every doubling, of jobs (1.7 to 1.9 times) and of workers (1.9 to 2.0 times). 1x4 and 4x1 count as equal: 4x1 is 11 to 13% faster.
2. *Upload steps:* 1x4 and 4x1 pass both, 1x1 passes only 4/s.
3. *Connections:* the measured peak was 13 per worker (1x8, big books). In the worst case one or two workers stay under 97 (43 and 62), but **four workers fail**: 19 + 5 + 4 x 19 = 100. More jobs in a worker do not raise its limit of 19.
4. *Memory:* pass.
5. *Stop and kill:* pass. SIGTERM took 21.1 s with exit 0, returned all four jobs, and each then succeeded once with the same number of chunks. After SIGKILL the sweep failed the four abandoned jobs and none of the four live ones.
6. *Next bottleneck:* not named. At 1x8 the worker's CPU is close (88% median, 90% needed).
7. *Default:* 1, because the real model gains nothing from two requests at once.

**The choice, and what else was considered.** Four or eight jobs would look better in the fake test, but with the default Ollama setup they finish no book sooner, make each request wait 3 to 5 times as long, and put more books back in the queue on every stop. More workers on the same Ollama server send the same parallel requests, so they should not help either (concluded from the table above, not run). What would change the default: an embedding service that finishes at least 25% more with two requests at once.

**What was expected and what came out.** 1x4 and 4x1 are about equal, as expected. 1x8 gained far more than expected (1.7 to 1.8 times over 1x4).

**Limits.**

- One laptop, middle mode (CPU at most 3.0 GHz, GPU capped at 1500 MHz, Lenovo Quiet). The runs used the SeaweedFS image that was `latest` on the laptop (digest `c2658820e763`), not the version `main` has pinned since.
- The synthetic big books have many pages but few bytes. Uploads may be 50 MB, so several large real files at once can need more memory than measured.
- Ollama ran with default settings; a server set to several slots, or a hosted embedding service, was not tested. Rate limits of a hosted service would also count.
- The stop and kill check ran with four jobs, not eight.

What to do with these numbers: [worker-concurrency.md](../operations/worker-concurrency.md).

Raw output: `experiments/load/results/` (`drain-r*`, `upload-*-r*`, `big-r1`, `embed-parallel`).

## Answers in progress: no limit, a limit, a limit with a short wait (#408)

### Fixed before the runs (2026-12-24)

Plan: Opus 5.6, 2026-12-24, not checked by anyone else.

**Question.** When more questions arrive than the answer model can handle, does a limit on answers in progress (ADR 0015) turn long waits that end in an error into quick refusals, without losing answers? Does the short wait before a refusal earn its place? What should the default limit be?

**Setup.** Two API containers (one process and one CPU each, 1536 MB) behind the load balancer above, one Redis, the real models: `qwen2.5:0.5b-instruct` for answers and `bge-m3` for questions, in one Ollama container on the graphics card, with Ollama's own defaults (its log says how many answers it works on at once). Seeded books as above, read by the real worker. Each question names a random topic and number, so Ollama cannot reuse the last prompt. The question limit per user is off, because one test user sends everything; abstaining is off, so every accepted question reaches the model. The driver runs inside the stack and sends questions on a schedule drawn beforehand (random gaps, one seed per round), whatever the answers do. It gives up on a question after 60 s.

**Step 1, capacity.** Limit off; 1, 2, 4, 8, 16 and 32 answers in flight, each for 40 s and at least 40 answers. Capacity is the answers per second at the chosen limit.

- *Rule for the default limit:* the largest of these numbers where p95 time to the first word is at most 10 s, with no error. If none passes, 1. Ten seconds is a third of the 30 s after which the app gives up on a silent model, which leaves room for longer answers and slower machines.
- The same step with Ollama on the processor (1, 2, 4, 8 in flight), because `compose.ollama.yaml` runs it there unless the graphics card file is added. Its limit goes into that file by the same rule. A limit measured on the graphics card alone could be far too high there.

**Step 2, overload.** 3 times the capacity for 60 s, in three arms: no limit, refuse at once (wait 0), and wait (3 s, at most 8 waiting per process). Two rounds, the second in reverse order.

**Step 3, bursts.** A light load of 0.3 times the capacity, plus three bursts of 1.5 times the limit, all sent at the same moment and far enough apart to clear (30 s, or twice the time the burst takes at capacity if longer). Two arms: refuse at once, and wait. Two rounds, the second in reverse order.

**Criteria.** Each must hold in both rounds.

1. *The test shows the problem:* without a limit, at least 10% of the questions in step 2 end in an error, a 503 from a search that ran out of time, or the driver giving up. Otherwise step 2 proves nothing about the limit.
2. *No timeouts with a limit:* in steps 2 and 3, no accepted question ends in an error or is given up, and p95 time to the first word is at most 15 s.
3. *Shared limit:* read together every 0.25 s, the two containers never report more answers in progress than the limit. A single reading of one more is allowed, since two containers cannot be read at exactly the same moment.
4. *Quick refusals:* every refusal is a 503 with `Retry-After`; p95 time to a refusal is at most 0.5 s when refusing at once and 3.5 s with the wait.
5. *No lost work:* with a limit, useful answers per second in step 2 (complete, first word within 15 s, counted over the 60 s plus the time to finish) are at least 80% of the capacity.
6. *The wait stays* only if it at least halves the refused questions in the bursts of step 3, and criterion 2 holds. Otherwise its default becomes 0.
7. *Disturbance:* a step in which p95 of the driver's own delay in sending is over 0.1 s is repeated, at most three times; the disturbed one stays in the results, marked.

**Changed after the trial, before any measured run (2026-12-24).** The criteria are untouched; two things in the setup changed.

- *Questions.* Ollama keeps many old prompts, not only the last one, and a repeated question took it 1 token of reading instead of about 2,300. The first driver drew the same questions in every step, so later steps would have looked too fast. Now every step draws its own, from a million numbers.
- *Memory.* Ollama may keep up to 8 GB of old prompts by default, about 27 MB for each question here, and Docker has 4 GB on this laptop. In the trial, answers slowed down over a few dozen questions until Docker stopped responding (memory running out is the likely cause; it was not read at the time). The test caps this at 256 MB (`LLAMA_ARG_CACHE_RAM`) and the container at 2.5 GB. So "Ollama's own defaults" above no longer holds for this one setting.

**Expected.** Ollama works on one answer at a time, so answers per second stay about flat from 1 in flight and the first word waits longer with each one added. Without a limit the queue in step 2 grows by about 2 s every second, so errors start after about 15 s, and the model goes on working on answers nobody waits for. The wait should pass criterion 6: in 3 s a few places come free.

**Known in advance.** With one answer at a time in Ollama, most of the limit is itself a queue in front of the model, so the short wait and a higher limit do nearly the same thing here. They differ with a server that works on many answers at once (vLLM, llama.cpp with slots), which this laptop cannot test. Synthetic books, one laptop, the GPU clock capped.

### Results on the graphics card (2026-12-24)

Laptop: Intel i7-9750H (at most 3.0 GHz), GTX 1660 Ti 6 GB with its clock capped at 1000 to 1500 MHz, Docker with 12 CPUs and 4.1 GB. Read live into `hardware-gpu.txt`, next to the raw results in `experiments/load/results/answers/`. No step was disturbed (p95 of the driver's delay at most 0.046 s), so none was repeated. Ollama used about 1.9 GB of the 2.5 GB allowed after the capacity steps.

**Step 1, capacity.**

| In flight | Answers per second | First word, p50 / p95 | Errors |
|---|---|---|---|
| 1 | 0.62 | 1.5 s / 1.7 s | 0 of 40 |
| 2 | 0.66 | 2.9 s / 3.3 s | 0 of 41 |
| **4** | **0.65** | **5.9 s / 6.5 s** | **0 of 43** |
| 8 | 0.65 | 12.2 s / 12.9 s | 0 of 47 |
| 16 | 0.67 | 23.1 s / 24.8 s | 0 of 55 |
| 32 | 0.21 | 20.3 s / 34.2 s | 52 of 71 |

By the rule, the limit is **4** and the capacity 0.653 answers per second. More in flight adds waiting, not answers.

**Step 2, overload** (1.96 questions per second for 60 s; round 1 / round 2).

| Arm | Questions | Answered | Refused | Failed | Useful answers per second | First word, p95 | Refusal, p95 |
|---|---|---|---|---|---|---|---|
| No limit | 119 / 99 | 10 / 20 | - | 109 / 79 | 0.09 / 0.10 | 28.1 s / 28.1 s | - |
| Refuse at once | 119 / 99 | 42 / 41 | 77 / 58 | 0 / 0 | 0.65 / 0.63 | 6.5 s / 6.2 s | 0.01 s / 0.01 s |
| Wait 3 s | 119 / 99 | 43 / 42 | 76 / 57 | 0 / 0 | 0.64 / 0.63 | 8.9 s / 9.0 s | 3.03 s / 3.02 s |

**Step 3, bursts** (three bursts of 6 questions, light load 0.2 per second; round 1 / round 2).

| Arm | Refused in the bursts, of 18 | Refused in all | First word, p95 | Refusal, p95 |
|---|---|---|---|---|
| Refuse at once | 6 / 8 | 7 / 8 | 6.1 s / 5.7 s | 0.07 s / 0.05 s |
| Wait 3 s | 3 / 4 | 3 / 4 | 8.4 s / 8.2 s | 3.24 s / 3.05 s |

**Criteria.** Each held in both rounds.

1. *Shows the problem:* yes. Without a limit 92% and 80% of the questions failed; 10% was needed.
2. *No timeouts with a limit:* yes. No accepted question failed; p95 to the first word was at most 9.0 s (15 s allowed).
3. *Shared limit:* yes. The two containers together never showed more than 4.
4. *Quick refusals:* yes. Every refusal carried `Retry-After`; p95 at most 0.07 s without the wait and 3.24 s with it.
5. *No lost work:* yes. At least 0.625 useful answers per second, 96% of the capacity.
6. *The wait stays:* yes, with no margin. It cut the refusals in the bursts from 6 to 3 and from 8 to 4, exactly the half that was asked, on small counts.

**What the wait does not do.** Under steady overload it refuses as many questions as before (76 against 77, 57 against 58), 3 s later, and the first word comes about 2.5 s later. It helps only in a short burst.

Rerun: the header of `experiments/load/answers.sh`, then `capacity gpu 1 2 4 8 16 32`, `round r1 4 0.653`, `round r2 4 0.653`.

### Quick check on the processor (2026-12-24)

**Not a full measurement.** The plan above asks for 1, 2, 4 and 8 in flight with at least 40 answers each. At the owner's request this was cut to 1 and 2 in flight with about 10 answers each, because it only sets the number for people who run the app without a graphics card, and there are no real users yet. The rule for the limit is unchanged.

Same laptop, processor at most 3.0 GHz, both models on the processor (`hardware-cpu-quick.txt`). Neither step was disturbed. Ollama's container peaked at 2.2 GiB of the 2.5 GiB allowed and was not stopped for memory.

| In flight | Answers per second | First word, p50 / p95 | Errors |
|---|---|---|---|
| 1 | 0.057 | 16.9 s / 23.3 s | 0 of 10 |
| 2 | 0.006 | 18.0 s (one answer) | 10 of 11 |

Neither step has its first word within 10 s, so by the rule the limit is **1**, and `compose.ollama.yaml` sets it. The failure at 2 is far too clear to depend on the small number of answers: all ten errors came at the 30 s after which the app gives up on a silent model. The time to the first word at 1 is rough, on ten answers. One answer at a time works but is slow, and a machine about a third slower than this one would run into the same 30 s with a single question.

Rerun: `answers.sh up` without `gpu`, then `HOLD=40 AT_LEAST=10 ./answers.sh capacity cpu-quick 1 2`.
