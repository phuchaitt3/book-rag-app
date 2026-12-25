# Where the app runs as it grows (#512): plan

**Status:** draft, nothing run. The fit check (step A) and the one-copy ramp (step B) settle the sizes marked *to set*. After that this file is frozen, with a commit, before the first measured jump. Later changes go under "Changes". **Open until:** [#512](https://github.com/phuchaitt3/book-rag-app/issues/512)

Plan: Claude Opus 5.6, 2026-12-25, not checked. It replaces the plan in the issue; "What changed" says why.

## Questions

1. After a jump in load, how long do readers wait with fixed copies, and with copies added by a rule?
2. Which signal should add an API copy: processor use, or answers in progress?
3. Does a rule on waiting books add workers when a processor rule would not?
4. From this: which kind of host first, and what measured event justifies the next step (managed platform, Kubernetes)?

## What changed from the issue, and why

- **A second load shape, with slow answers.** The issue used one shape, where the fake model is fast and the API's processor is always the limit. There, both signals rise together and the test cannot tell them apart. With slow answers, many are in progress while the processor is nearly idle.
- **The jump is set from the measured capacity of one copy,** not fixed at 40 to 320 users. The copies here are smaller than in the earlier tests.
- **The model server is part of the answer.** All copies share one limit of 4 answers in progress (ADR 0015). In the earlier test one copy carried 160 chatting users, which is about 34 answers in progress (calculated: 160 users, 2.7 s of every 12.7 s). So with the shipped setup the model server is full long before a second copy helps. The decision record must say this next to any scaling rule.
- **A free GitHub-hosted runner runs it** (4 processors, 16 GB of memory), not the desktop PC as first planned: equal runs on the PC were no closer together (52% against 41 to 95%; [trial](TRIAL-runner.md), "Result on the PC"). Every setup that is compared runs in one job, because each job can get another processor model. The sizes come from the runner: one copy carries 120 to 150 users there.
- **All setups run on the same local Kubernetes,** also the fixed ones, so only the rule differs.

## Setup

- Kubernetes: k3s 1.36.8 from its official image (`rancher/k3s`, digest pinned in `compose.yaml`; KEDA 2.21 is tested with Kubernetes 1.34 to 1.36, so not 1.37), one privileged container. It brings the metrics server and the Traefik ingress. Traefik watches the copies itself and spreads single requests; a plain service would spread connections, and k6 keeps its connections open, so new copies would get little.
- Postgres, the file store, Redis and k6 stay outside the cluster, as plain containers with fixed addresses (a managed database is outside too). Images are loaded into k3s with `docker save` and `ctr images import`.
- Processor rule: the built-in autoscaler. Answers rule and waiting-books rule: KEDA 2.21.2. Its Redis scaler reads the size of the sorted set that ADR 0015 uses (checked in its source: `pkg/scalers/redis_scaler.go` calls `zcard` for a sorted set; the documentation only speaks of lists). That set is only written when `ANSWER_LIMIT` is above 0, so set it high (for example 500) for both signals. Expired entries leave the set only when a new question arrives.
- One API copy: one process, 0.5 processor, 768 MB. At most **3** copies: 20 connections each, plus 19 for the worker and 5 for the web app, is 84 of the 97 allowed (`docs/operations/api-processes.md`).
- Planned processor use, of 4: API 1.5, database 1, k6 about 0.5, k3s and Traefik about 0.5 (guesses, checked in step A).
- Load: `experiments/load/k6/chat_reads.js` with a jump added and one row per request written out, so recovery can be read over time. Fake models as in `docs/benchmarks/load-test.md`, section 2.
  - *Fast answers:* first word 0.8 s, 0.03 s per word.
  - *Slow answers:* first word 3 s, 0.3 s per word (about 21 s per answer; own guess for a busy small model).

## Limits, fixed before any run

| What | Limit | Source |
|---|---|---|
| Response start p95, errors | 1.0 s, 1% | the earlier load tests |
| Recovery: time from the jump until every later 10 s window is inside both limits | 90 s | own guess: 15 s metrics + 15 s autoscaler round + about 15 s start, twice |
| Difference that counts between two setups | 25% | two equal runs differed by about 25% in the first load test |
| Autoscaler target | processor 60% of the copy's limit; answers: 60% of what one copy carried in step B | Cloud Run's default share |

An own guess cannot reject a design alone: a miss of the 90 s is reported with where the time went.

## Steps

- **A. Fit check** (it can end the plan alone). Everything started, three copies, the heaviest jump once. Fails if the machine is above 90% processor for the whole hold, a container is killed for memory, or k6 is the limit. Then halve the size per copy once; if it still fails, report that and hand it to the laptop or stop.
- **B. One copy, rising load,** both shapes: the highest passing step is its capacity C. The jump goes from C/4 to 2C (*to set*).
- **C. Fast answers:** 1 fixed, 3 fixed, processor rule 1 to 3, answers rule 1 to 3; three jumps each, order rotated.
- **D. Slow answers, same user numbers as in C** (not twice this shape's own capacity: there the processor would be the limit again and both signals would rise together). 1 fixed, processor rule, answers rule. *Expected:* the processor rule adds nothing; the answers rule adds copies. The fixed copy shows whether they were needed at all. The answers target comes from step B with fast answers; what the same target does with slow answers is the point of this step.
- **E. Stop one of two copies under load,** one run with fast and one with slow answers: no failed request. Slow answers last about 21 s, and the app waits 20 s for running answers after a stop signal, so the slow run may cut some off.
- **F. Workers:** 100 waiting books, the processor rule against a rule on waiting books (1 to 3 workers); one run each. If the processor rule adds nothing, that run is also the one fixed worker. The fake embedder takes 2 s per batch here, or one worker would empty the queue before any rule acts (it did 2.1 books a second at 0.3 s). One API copy only: 3 API copies and 3 workers could open 60 + 57 + 5 = 122 database connections, over the 97 allowed. The queue is in Postgres now and moves to Redis (ADR 0014); the signal stays, its source changes.
- **G. Managed platforms from their documentation only,** no account: which signals they scale on, the smallest number of copies, whether workers scale, how a stop is announced. Read; notes in `platforms.md`.

Per jump: recovery time, failed requests, copy-minutes, time of each added copy (rule fired, created, ready), database connections.

**How the results decide.** The API signal is the rule that recovers in all jumps of both shapes; if both do, the one with fewer copy-minutes, and with a difference under 25% the one that needs no extra part. Fixed against automatic: report the share of the day at peak load at which automatic copies cost less; no limit is set, because there is no real traffic. Kubernetes is chosen only if a signal the runs show to be needed is missing from the managed platforms in G. "Fixed copies are enough for the first deployment" is a valid result.

**Pause after step B** (user, 2026-12-25): run steps A and B only, about 15 minutes, show the numbers, then the user decides on C to F (two jumps per setup, about 60 minutes more, or three, about 95).

**Machine time:** about 1.5 to 2 hours (rough guess: 25 to 30 runs of about 4 minutes; no earlier run of this kind). A run is longer than a minute because the autoscaler decides only every 15 s.

## Not covered

Real models, more than one machine, a real network, the platform's own start time of a new copy, prices.

## Changes

None yet.
