# Trial: the scaling test's stack on a GitHub-hosted runner (#512)

**Status:** finished 2026-12-25. **The stack runs there (limit 1 held); the 95th percentile of equal runs is not within 25% (limit 2 missed).** By the rule below, the user decides whether the longer runs go there. See "Result".

Plan: Claude Opus 5.6, 2026-12-25, not checked.

**Question.** Can the longer runs of `PREREG-512.md` go to a free GitHub-hosted runner (4 processors, 16 GB of memory) instead of the PC? That needs two answers: does the stack run there, and how far apart are equal runs?

**What runs** (`trial.py`, started by `.github/workflows/scaling-trial.yml`): one short job that exercises every step and is not a result, then three equal jobs side by side, each on its own machine. Per job:

- *Fit:* three copies, 15 then 120 chat + 120 read users, held for 90 s. This is step A of the plan.
- *Capacity:* one copy, 20, 40, 60, 80 users, 30 s each, twice. This is step B with fast answers.
- *Equal runs:* one copy, 40 users for 75 s, five times. If 40 is not below the capacity seen in the short job, the number is lowered before the three jobs start.

**What is compared.** The fake model waits 850 ms before its first word, so whole response times look equal in any two runs. The app's own part is the start time minus 850 ms.

**Limits, set before any run** (own judgement unless named)

1. *It runs:* in all three jobs the stack starts without a change by hand, and the fit run passes step A's rules: the machine is not above 90% processor for the whole hold, no container is killed for memory, no copy restarts, at most 1% failed requests.
2. *It is steady enough:* in every job, the five equal runs lie within 25% ((largest - smallest) / median) for the 95th percentile of the app's own part and of the read requests. 25% is the difference between two setups that counts in `PREREG-512.md`; noise as large as that would hide it.

Both hold: the longer runs go there. Only the first: the user decides, with the numbers. The first fails: they stay on the PC.

Reported without a limit: the spread between jobs, the processor models, processor time taken by other virtual machines on the host, and the time of a fixed piece of work before each run. Setups that are compared always run in one job, so the spread between jobs does not decide.

**Not covered:** the autoscaler rules and recovery times (steps C to F), which the user decides on after this; other hours of the day.

## Changes before the measured runs

After the first short job (2026-12-25, run 51732699040; the stack started without a change):

- **The fixed wait is 50 ms, not 850.** The API sends the response headers when the search is done, before the model's first word, so only the fake embedding wait is inside the start time. The limits above stay, with 50 for 850.
- **Times are written with two decimals.** In whole milliseconds, one step on a read time of 5 ms is already 20%.
- **The load is higher.** One copy used about 0.12 processor at 60 users (the PC: about 0.1 at 12), so 0.5 processor should be full near 250 users (estimate, a straight line). New sizes: fit 60 then 500 users, capacity 120, 180, 240, 300, 360, equal runs at 150. A second short job tries them; the equal runs are then set to about 60% of the capacity it shows.

After the second short job (run 51733619860), the final sizes:

- **One copy is full between 120 and 180 users,** not near 250: 0.32 processor at 120, the full 0.5 from about 180, and the 95th percentile of the response start went from 0.58 s to 3.8 s. That job had an older processor model than the first (the fixed work took 31.6 ms against 23.2).
- *Fit:* 30, then 300 users, a little over twice one copy's capacity. The short job held 500 users on three copies at 72% processor at most, with no failed request, but far over the 1 s limit, so 500 is more than the test needs.
- *Capacity:* 60, 90, 120, 150, 180. *Equal runs:* 80 users for 60 s, five times (about 60% of 120 to 150).
- *Added, reported without a limit:* three equal runs at 120 users, because small disturbances show most near the limit.

## First three jobs: invalid for limit 2, repeated

Run 51734815479 (`results/runner/first-job*.json`). Limit 1 held in all three jobs. Limit 2 was missed in all three: the five equal runs were 49 to 86% apart in the app's own part and 22 to 54% in read requests.

- **Cause, a fault in `run.py`:** the loops that sample the database and the cluster every 5 s were stopped with `pkill`, which neither container has (checked in both images), and the failure was ignored. So every run left its loops running, and the last of the eleven runs carried ten extra sets.
- **It shows in the figures:** at the same 80 users the machine's processor use rose from run to run in every job (19 to 26%, 19 to 25%, 18 to 28%), while the fixed work stayed within about 1% and no processor time was taken by other virtual machines.
- **Fixed:** each loop now ends when its own file is removed, and the run stops with an error if it does not.
- **Repeat:** the same three jobs, sizes and limits. If limit 2 is missed again, that counts.

Before the repeat ended, a third short job (run 51739462762) did the equal run four times: no loop left behind, no climb (10 to 11% processor each time).

## Result

Run 51738773787 at commit 065fab7, three jobs of about 27 minutes (`results/runner/second-job*.json`). Each job got another processor model.

**Limit 1, it runs: held in all three.** No change by hand; k3s with full system rights works. Three copies at 300 users: the machine was 43 to 53% busy (median; 71% at most), no failed request, no restart, no kill for memory. The database reached its own limit of one processor for a moment in two jobs, so in the longer steps it can become the bottleneck before the API does.

**Limit 2, equal runs within 25%: missed in all three.** Spread = (largest - smallest) / median.

| | Job 1 (Xeon 8573C) | Job 2 (Xeon 8370C) | Job 3 (EPYC 9V74) |
|---|---|---|---|
| App's own part of the start, 95th percentile, 80 users | **71%** (22 to 41 ms) | **95%** (26 to 54 ms) | **41%** (20 to 31 ms) |
| Read requests, 95th percentile, 80 users | **29%** (12 to 16 ms) | 7.5% (14 to 15 ms) | **29%** (10 to 14 ms) |
| App's own part, median, 80 users | 2.6% | 4.4% | 14% |
| Requests per second, 80 users | 0.2% | 0.2% | 0.3% |
| App's own part, 95th percentile, 120 users | 115% (184 to 1030 ms) | 41% (868 to 1344 ms) | 13% (569 to 643 ms) |
| One copy carries (two rising loads) | 120, 120 | 120, 120 | 150, 150 |
| Fixed work, 80-user runs | 34.8 to 35.6 ms | 38.4 to 38.6 ms | 27.6 ms |

- **What is steady:** throughput, the median, the number of users one copy carries, and the machine itself (fixed work within about 2%, no processor time taken by other virtual machines, other programs under 1%).
- **What is not:** the slowest requests. At 80 users the difference is 10 to 30 ms against a limit of 1 s. Near a copy's capacity it is several hundred ms and can decide whether a run passes.
- **Probable cause** (inference, not tested): the test itself. Users arrive at random, and a copy that has used up its 0.5 processor for a moment has to wait, so a few requests decide the 95th percentile. Then the PC would show the same. The equal runs have not been made on the PC, so this does not show that the runner is as steady as the PC, or steadier.
- **For the longer steps, wherever they run:** at least three jumps per setup in rotating order (as planned), and no conclusion from the 95th percentile of a single run near capacity.

## The same runs on the PC (user, 2026-12-25): plan, written before the run

**Question.** Does the PC repeat the slowest requests more closely than the runner, or does the test itself spread them?

- **Sizes matched by load, not by users.** A short check on the PC (15, 30, 45, 60 users, then three equal runs of 20 s; no climb, no loop left) showed one copy full between 45 and 60 users, against 120 to 150 on the runner. So: five equal runs at 30 users for 165 s, then three at 48 users for 150 s. The longer holds measure as many chats as on the runner (about 371 and 551), because a 95th percentile from fewer requests spreads more by itself.
- **Disturbance:** a run in which other programs used over 15% of the processors is repeated, at most three times, and kept in the file, marked. 15% is the figure of the earlier reservation test.
- **How it is read,** by the spread of the app's own part at the 95th percentile over the five runs, the figure that was 41, 71 and 95% on the runner:
  - 41% or more: the PC is no steadier. The longer runs go to the runner.
  - 25% or less, and read requests within 25% too: the PC is steadier. The longer runs stay on the PC.
  - Anything else: not settled; the user decides.
- One set of five runs on the PC stands against three on the runner, so a result close to a limit is weak.

**State, 2026-12-25 14:30:** started at 14:12 and stopped at about 14:28, in the fifth of eight runs, because the user needed the PC. Four runs at 30 users were finished: three undisturbed, the fourth disturbed (other programs 16.4%). They are kept in `results/pc/stopped-run.json`. The test starts again from the first run, because the containers were removed and equal runs must share one session; the reading rule is not applied to the stopped part. The earlier short check is `results/pc/short-check.json`.

**Commands** (from `experiments/scaling`; about 3 minutes to start, then about 27, calculated from the holds):

- Start: `python ~/claude-config/scripts/gpu_run.py hold --resource ram --wait --purpose scale512 --max-minutes 90 -- "C:/Program Files/Git/usr/bin/bash.exe" -lc "cd <this folder> && bash up.sh && echo SEEDED"`. Plain `bash` there is Windows' own Linux shell, which does not reach Docker.
- Run: `python ~/claude-config/scripts/gpu_run.py quiet --wait --purpose "scale512 PC comparison" --max-minutes 45 -- uv run --no-project --with psutil python trial.py pc`. The result is `results/trial.json`; copy it to `results/pc/`.
- Stop: `docker compose -p scale512 down -v` (all volumes are this test's own).
- A push that changes `run.py`, `trial.py` or the workflow file starts three jobs on the runner. Put `[skip ci]` in the commit message to prevent it.

**Also measured on the runner:** its disk showed 145 GB with 85 GB free in the first short job, where the documentation says 14 GB.
