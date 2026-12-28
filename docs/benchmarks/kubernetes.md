# Can the app run on Kubernetes? (#512)

**Yes, as it is.** All ten checks passed in all three repeats (2026-12-25), and no app code was changed for it. This says that it works, not that it is needed: see "Is it worth it here?".

Kubernetes is a system that runs containers on one or more machines: it adds and removes copies by a rule, replaces lost ones and rolls out new versions. Plan and limits, written before the runs: [FEASIBILITY.md](../../experiments/scaling/FEASIBILITY.md). Asked for by the owner.

**Setup.** k3s 1.36.8 (a small Kubernetes) with KEDA 2.21.2 (an add-on that scales on outside signals), on GitHub-hosted runners with 4 processors and about 16 GB. Three parts, each repeated three times, each time on its own machine, whose processor model differed. One API copy: one process, 0.5 processor, 768 MB. Postgres, Redis and the file store ran beside the cluster. All models are fakes with set delays. "100 users" is 100 people chatting and 100 reading.

## Results

| Check | Limit | Repeat 1 | Repeat 2 | Repeat 3 |
|---|---|---|---|---|
| Whole app: sign up, upload, ask | page loads, no answer without a login, book read, answer comes | pass | pass | pass |
| Grow on processor use, 30 to 300 users | 3 copies, at most 1% failed | 14 of 20,477 failed (0.07%) | 0 of 27,877 | 2 of 27,048 (0.01%) |
| Grow on answers in progress, 30 to 300 users | the same | 5 of 25,380 failed (0.02%) | 0 of 28,950 | 0 of 28,685 |
| Shrink, 300 to 30 users | fewer than 3 copies, no failed request | 3 to 1, none of 19,472 | 3 to 1, none of 20,665 | 3 to 1, none of 20,672 |
| Stop 1 of 2 copies, 100 users | no failed request, 2 ready again | none of 8,136; 6.5 s | none of 8,139; 4.2 s | none of 8,139; 5.9 s |
| Kill 1 of 2 copies, 100 users | ready within 60 s, no failure later than 30 s after | 6.2 s; 28 failed, all within about 3 s | 3.5 s; 20 failed, the same | 6.0 s; 43 failed, the same |
| Update, 2 copies, 100 users | no failed request | none of 8,131; 10.5 s | none of 8,132; 10.5 s | none of 8,135; 11.1 s |
| Bad update (cannot reach the database) | no failed request, old copies serve | none of 8,130 | none of 8,146 | none of 8,137 |
| 100 waiting books, 1 to 3 workers | 3 workers, all read | all read, 87 s | all read, 92 s | all read, 89 s |
| Kubernetes and KEDA with no copy of the app | no limit | 1.11 GiB | 1.05 GiB | 1.08 GiB |

By the reading rule of the plan, all checks passed means "feasible as it is".

**What the runs do not say**

- **Which signal should add a copy.** Response times are information only here, because the slowest requests differ by 41 to 95% between equal runs on these machines ([trial](../../experiments/scaling/TRIAL-runner.md)). That was measured apart: [scaling.md](scaling.md).
- **That readers notice nothing when load jumps.** They do. Load rose tenfold within 15 s, and until the new copies were ready the slowest 5% of answers took 4 to 25 s to begin, with both rules (limit in the load tests: 1 s). In only one of six runs did they get back under 1 s within 90 s and stay there. Part of this is the load itself: on the slowest machine, 300 users were too many even for three copies.
- **Real models, several machines, a lost machine, HTTPS, a hosted cluster and its price** were not tried.
- **A killed copy always costs the answers it was writing.** No platform changes that; keeping them needs another design ([#494](https://github.com/phuchaitt3/book-rag-app/issues/494)).

## What would have to be done first

| Finding | Status |
|---|---|
| A worker told to stop while it is starting ignores it and is killed after 30 s (30.6 to 32.0 s in three of three runs, against 1.0 to 1.8 s for a worker that has been running for 20 s) | [#543](https://github.com/phuchaitt3/book-rag-app/issues/543) |
| The web image only runs the development server | part of the first deployment, [#23](https://github.com/phuchaitt3/book-rag-app/issues/23) |
| An update at three API copies starts a fourth. With one worker and the web app that could open 104 database connections, over the 97 allowed (calculated; the most seen with three copies was 60) | known limit at the time of the runs. Since the upload queue moved to Redis, four copies can open 71, which fits ([api-processes.md](../operations/api-processes.md)) |

None of these is special to Kubernetes: any platform that adds and removes copies meets them.

## Is it worth it here?

**Recommendation: not now.** Keep the containers as they are, so that the move stays possible. This was the reading of the model that ran the test. [Decision 0018](../adr/0018-one-fixed-copy-on-one-server.md) follows it.

- **The platform is not what limits the app.** All copies share one limit of 4 answers in progress, because they share one model server ([ADR 0015](../adr/0015-shared-limit-on-answers-in-progress.md)), and the database connections allowed three API copies (five since the upload queue moved to Redis). The runs here raised the first limit to 500 to test the platform at all.
- **Managed platforms cover the same needs.** By their documentation, several add copies on processor use or on requests in progress, and one has scaling on waiting work built in ([notes](../../experiments/scaling/platforms.md)). None was tried.
- **It has a fixed cost.** About 1.1 GiB of memory before the app starts, and a cluster that somebody must update and watch.

**What would change this:**

- a needed signal that the managed platforms lack (the runs since then showed none);
- a stop time too short for the answers, for example the 10 s of Cloud Run against the up to 20 s the app waits;
- the need to run the model servers in the same system, or to move between hosts.

## Run it again

Start the workflow "Kubernetes check" by hand (`gh workflow run kubernetes-check.yml`; `-f mode=smoke -f part=app` for a short try). The full run is nine jobs side by side and took 14 minutes. A green job does not mean that the checks passed: read `results/checks.json` in each artifact.

Data: `experiments/scaling/results/kubernetes/`, one file per part and repeat with its processor. Run 51762892365, commit e925bc7. An earlier short trial failed two checks through mistakes in the test; both are described under "Changes" in the plan.
