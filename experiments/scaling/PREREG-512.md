# Where the app runs as it grows (#512): plan

**Status:** done, 2026-12-25. Results: [scaling.md](../../docs/benchmarks/scaling.md); decision: [0018](../../docs/adr/0018-one-fixed-copy-on-one-server.md). The plan was frozen before the first measured jump; what changed after that is under "Changes".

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
- **A free GitHub-hosted runner runs it** (4 processors, 16 GB of memory), not the desktop PC as first planned: equal runs on the PC were no closer together (52% against 41 to 95%; [trial](TRIAL-runner.md), "Result on the PC"). Every setup that is compared runs in one job, because each job can get another processor model. The sizes come from the runner: one copy carries 120 to 150 users there (step B).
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
| Autoscaler target | processor 60% of the copy's limit; answers: 15 per copy, 60% of the 26 one copy carried in step B with fast answers | Cloud Run's default share |

An own guess cannot reject a design alone: a miss of the 90 s is reported with where the time went.

## Steps

- **A. Fit check** (it can end the plan alone). Everything started, three copies, the heaviest jump once. Fails if the machine is above 90% processor for the whole hold, a container is killed for memory, or k6 is the limit. Then halve the size per copy once; if it still fails, report that and hand it to the laptop or stop.
- **B. One copy, rising load,** both shapes: the highest passing step is its capacity C. Done; see "Sizes".
- **C. Fast answers, 30 to 240 users** (C/4 to 2C; 240 held for 165 s): 3 fixed, processor rule 1 to 3, answers rule 1 to 3. The three fixed copies show that this machine can carry the jump at all. If they do not recover within 90 s, the round says nothing about the rules and that job runs again, once.
- **D. Slow answers, 15 to 90 users** (90 held for 165 s): processor rule, answers rule. *Expected:* one copy carries the load, the processor rule adds nothing, and the answers rule goes to three copies that nobody needs. If the processor rule adds nothing, its run is also the one fixed copy. If one copy does not stay inside the limits, the expectation is wrong and the answers rule was right.
- **E. Stop one of two copies under load, slow answers,** 100 users, about 30 answers on the stopped copy: no failed request. A stop leaves about 25 s (5 s before the signal, then 20 s in the app) for answers of about 21 s, so expect none cut off.
- **F. Workers:** 100 waiting books, the processor rule (60%) against a rule on waiting books (one worker per 20, 1 to 3 workers). If the processor rule adds nothing, that run is also the one fixed worker. The fake embedder takes 2 s per batch here, or one worker would empty the queue before any rule acts (it did 2.1 books a second at 0.3 s). *Limit of this step:* the fake embedder only waits, so an idle processor is built in; that a real worker's processor is idle rests on another measurement (13%, `docs/operations/worker-concurrency.md`). One API copy only: 3 API copies and 3 workers could open 60 + 57 + 5 = 122 database connections, over the 97 allowed. The queue is in Postgres now and moves to Redis (ADR 0014); the signal stays, its source changes.
- **G. Managed platforms from their documentation only,** no account: which signals they scale on, the smallest number of copies, whether workers scale, how a stop is announced. Read; notes in `platforms.md`.

Per jump: recovery time, failed requests, copy-minutes, time of each added copy (rule fired, created, ready), database connections.

**Rounds.** Three jobs per part, each on its own machine, and every job runs each setup of its part once, in rotated order. Setups are compared only inside a job; the three jobs are the three repeats. C, D with E, and F are separate parts, because nothing is compared between them. All nine jobs run side by side.

**How the results decide.** The API signal is the rule that recovers within 90 s in all rounds of both shapes; if both do, the one with fewer copy-minutes, and with a difference under 25% the one that needs no extra part. If neither does, no rule is chosen and the report says where the time went. The 90 s are an own guess, so the report also says whether 60 or 120 s would change the choice. If D goes as expected, the report names the price of the answers rule next to any choice of it: how many copies it runs that are not needed. Fixed against automatic: report the share of the day at peak load at which automatic copies cost less; no limit is set, because there is no real traffic. Kubernetes is chosen only if a signal the runs show to be needed is missing from the managed platforms in G. "Fixed copies are enough for the first deployment" is a valid result.

**Time** (calculated from the short trial, run 51773607764): C about 17 minutes per job, D with E about 16, F about 10, each with 3 to 5 minutes to start the stack. Side by side about 20 minutes, about 2.2 hours of free machine time in all. Nothing starts before the user's yes (2026-12-25).

Start: `gh workflow run scaling-trial.yml --ref <branch> -f mode=steps`. Script: `steps.py`.

## Sizes, from steps A and B

Four machines carried the fast load: the three of the runner trial (`TRIAL-runner.md`), then the one of run 51773604256 (`results/runner/sizes.json`, EPYC 7763). Only the last did the slow half of step B, which had been left out, once; the processor figures are from it too.

| One copy | Fast answers | Slow answers |
|---|---|---|
| Users carried (start p95 up to 1.0 s) | 120, 120, 150; 120 | 130 (170 misses: 1.17 s) |
| Answers in progress there | 26 to 30 at 120 users | 65 |
| Processor at 90 users, of 500 | 284 | 198 (40%) |

- **C = 120 users,** the lowest of the four machines, so the jump goes from 30 to 240. The 300 users of the Kubernetes check were too many for three copies on the slowest machine.
- **The answers one copy can carry depend on how long an answer lasts:** about 26 fast ones, about 65 slow ones. So no single answers target fits both shapes; D measures what that costs.
- **D goes to 90 users, not to 240 as first planned.** Readers load pages at the same rate in both shapes, so at 240 users the pages alone would fill one copy's processor, both rules would act, and D would show nothing. At 90 users one copy uses 40%, under the 60% target. It starts from 15: at 20 the short trial already got a second copy before the jump, because slow answers start together.

**Left out of the first plan, with the reason**

- *One fixed copy with fast answers:* known from step B. One copy misses the 1 s limit at 150 users on three of four machines and at 180 on all three tried, so 240 needs no run.
- *One fixed copy with slow answers:* the processor rule's run is the same thing, if it adds nothing.
- *Stopping a copy with fast answers:* done three times in the Kubernetes check, no failed request (`docs/benchmarks/kubernetes.md`).

## Not covered

Real models, more than one machine, a real network, the platform's own start time of a new copy, prices.

## Changes

**2026-12-25, after the first round (run 51785458706), before the second: step C runs again with random pauses.**

- *What was wrong:* every simulated reader paused exactly 10 s between questions. Readers held up together after the jump asked again together, every 13 to 14 s: up to 84, 76 and 94 questions in one second against 18 to 19 on average (`fast` jobs 1 and 3). The three fixed copies never had a pile-up, so their load stayed more even (at most 47 in one second). The setups did not carry the same load, and the later misses that decide "recovered" fall in these waves.
- *What changes:* only `load.js`. The pause is random, half to one and a half times the same mean (10 s for questions, 3 s for page loads). Sizes, limits, targets, order and the deciding rule stay.
- *How it is read:* the second round decides about step C, whatever it shows. Both rounds are reported. If again neither rule recovers within 90 s in all three jobs, no rule is chosen; there is no third round, except the one repeat already allowed when the fixed copies fail.
- *Not repeated:* D and E had no pile-up (response start p95 at most 0.16 s), F has no readers.
- *Known before the second round, so not a prediction:* the answers rule had three copies ready after 19 to 22 s, the processor rule after 80 s, and in job 3 it stopped at two copies, just under its 60% target.
