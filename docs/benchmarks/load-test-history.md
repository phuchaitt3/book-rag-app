# Load test: history (#227)

Pass criteria and expectations fixed before runs, moved here word for word. The current results are in [load-test.md](load-test.md).

## API processes: criteria and expectation (#466), fixed before the runs (2026-12-24)

<!-- numcheck: ok: thresholds and expectations fixed before the run, not measured figures -->

**Criteria.**

1. *Capacity* of a configuration: the highest step that passes every chat and read SLO in **both** rounds. A step that passes once is reported as "on the edge", not as capacity.
2. *More processes keep helping* from N to 2N when, at the lowest step that N fails, requests per second rise by at least 25% or start p95 falls by at least 25%, in both rounds (two identical runs in the first test differed by about 25%, so less is noise).
3. *Connections*: a count is acceptable when the measured peak **and** the worst case (every pool full: API processes, worker and web app) stay under the database's limit for ordinary users (`max_connections` minus the reserved ones), and no request fails for lack of a connection.
4. *Next bottleneck*: named only if a container is at 90% or more of its CPU limit at the failing step; otherwise "not found".
5. The default stays one process per container, whatever the result (decided beforehand, from FastAPI's, Cloud Run's and Kubernetes' documentation: the platform adds copies). The runs decide what the documentation says about raising it.

**Expected.** One process: 160, as before. Two: 320 is missed narrowly. Four: 320 passes; 640 fails, with the database or the connection total as the next limit.

## API containers: criteria and expectation (#472), fixed before the runs (2026-12-24)

<!-- numcheck: ok: thresholds and expectations fixed before the run, not measured figures -->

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

## Jobs per worker: criteria and expectation (#467), fixed before the runs (2026-12-24)

<!-- numcheck: ok: thresholds and expectations fixed before the run, not measured figures -->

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

## Answers in progress: criteria (#408), fixed before the runs (2026-12-24)

<!-- numcheck: ok: thresholds and expectations fixed before the run, not measured figures -->

**Criteria.** Each must hold in both rounds.

1. *The test shows the problem:* without a limit, at least 10% of the questions in step 2 end in an error, a 503 from a search that ran out of time, or the driver giving up. Otherwise step 2 proves nothing about the limit.
2. *No timeouts with a limit:* in steps 2 and 3, no accepted question ends in an error or is given up, and p95 time to the first word is at most 15 s.
3. *Shared limit:* read together every 0.25 s, the two containers never report more answers in progress than the limit. A single reading of one more is allowed, since two containers cannot be read at exactly the same moment.
4. *Quick refusals:* every refusal is a 503 with `Retry-After`; p95 time to a refusal is at most 0.5 s when refusing at once and 3.5 s with the wait.
5. *No lost work:* with a limit, useful answers per second in step 2 (complete, first word within 15 s, counted over the 60 s plus the time to finish) are at least 80% of the capacity.
6. *The wait stays* only if it at least halves the refused questions in the bursts of step 3, and criterion 2 holds. Otherwise its default becomes 0.
7. *Disturbance:* a step in which p95 of the driver's own delay in sending is over 0.1 s is repeated, at most three times; the disturbed one stays in the results, marked.

## Answers in progress: expectation (#408), fixed before the runs (2026-12-24)

<!-- numcheck: ok: thresholds and expectations fixed before the run, not measured figures -->

**Expected.** Ollama works on one answer at a time, so answers per second stay about flat from 1 in flight and the first word waits longer with each one added. Without a limit the queue in step 2 grows by about 2 s every second, so errors start after about 15 s, and the model goes on working on answers nobody waits for. The wait should pass criterion 6: in 3 s a few places come free.
