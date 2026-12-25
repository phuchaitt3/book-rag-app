# Can this app run on Kubernetes? (#512): plan, written before the runs

**Asked by the user, 2026-12-25.** Plan: Claude Opus 5.6, 2026-12-25, not checked.

**Question.** Does the app work on Kubernetes, with the things people choose it for: copies added and removed by a rule, a lost copy replaced, updates without a pause? This is a yes or no per check. Which scaling signal is better, and whether Kubernetes is worth it here, stay with `PREREG-512.md`.

**Where.** k3s on GitHub-hosted runners (free, 4 processors, 16 GB), the stack of `TRIAL-runner.md`. Three parts, each on its own machine, three times. Nothing is compared between parts. The spread of the slowest requests found in that trial does not matter for yes or no checks; response times are reported only as information.

**Load.** Fake models with delays, as in `PREREG-512.md`. "100 users" is 100 chatting and 100 reading; one copy carried 120 to 150 on these machines.

## Checks and limits

A check passes when it passes in all three repeats.

| Check | What happens | Passes when |
|---|---|---|
| Whole app | web, API, worker and sign-in tables with their shipped start commands; sign up, upload a book, ask | page loads, a request without a login is refused, the book is read, an answer comes |
| Grow, processor rule | 30 to 300 users | 3 copies, at most 1% failed |
| Grow, answers rule | the same, a copy per 15 answers in progress (60% of about 25 on one full copy, calculated) | the same |
| Shrink | 300 to 30 users, copies may go after 30 s | fewer than 3 copies, no failed request |
| Stop a copy | 1 of 2, normal stop, 100 users | no failed request, 2 ready again |
| Crash | the process of 1 of 2 is killed at once | ready again within 60 s, no failure later than 30 s after the kill |
| Update | new version, one copy at a time | no failed request |
| Bad update | the new version cannot reach the database | no failed request, both old copies serve, the new one gets no traffic |
| Waiting books | 100 books, one worker, a worker per 20 waiting books | 3 workers, all books read |
| Idle cost | no copy of the app runs | no limit; memory and processor use are reported |

**Sources of the limits.** 1% failed and no failed request on a stop: the earlier load tests (`docs/benchmarks/load-test.md`). 60 s and 30 s after a crash: own guess, nothing found. Answers in progress on a killed copy are lost on any platform, so failures at the kill itself are counted, not judged. Recovery inside 90 s is reported from `PREREG-512.md`, not judged here.

**Reading.** All checks but "bad update" and "idle cost" pass: feasible as it is. One fails: say why, and whether the fix is in the app, in its setup or in Kubernetes. A fix is a change under "Changes", and that part runs again in full.

## Not covered

Real models and a graphics card in the cluster, more than one machine (so also a lost machine), a database inside the cluster, a hosted cluster and its price, HTTPS.

## Changes

After the short trial (2026-12-25, run 51758076762, eight of ten checks passed), before the full run:

- **Whole app:** the test called the web app within a second of "ready", before the ingress knew it (503). It now waits until both addresses answer.
- **Waiting books:** all books are uploaded before the first worker starts, and the worker of the whole-app check must be gone first. It was told to stop while still starting, went on, and read the books without the test's delay. Probable cause, from the start command: the shell that runs the set-up step passes no stop signal on.
- **Added, not judged:** how long a worker takes to go when told to stop while it starts, and after 20 s (at the end of the part "app"). It confirms or rejects the probable cause above.
- The limits are unchanged.

## Result, 2026-12-25

Full run 51762892365 (commit e925bc7): all ten checks passed in all three repeats, so by "Reading" the app is **feasible on Kubernetes as it is**. Figures, open findings and the recommendation: [docs/benchmarks/kubernetes.md](../../docs/benchmarks/kubernetes.md). The unjudged worker measurement showed that a worker ignores a stop signal while it starts (#543).

Short trials before it, not results: run 51758076762 (eight of ten passed; two failed through the test itself) and run 51759533063 (both fixes, passed).
