# Trial: the scaling test's stack on a GitHub-hosted runner (#512)

**Status:** limits written before the first run; the first three jobs are invalid for limit 2 (below); the repeat follows this commit.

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
