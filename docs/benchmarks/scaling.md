# Which signal should add a copy? (#512)

**Processor use, for the API.** Copies added when a copy uses more than 60% of its processor brought response times back within 90 s in every run, and used fewer copies than a rule on answers in progress. **For the worker, the number of waiting books:** the processor rule never added a worker. Both hold only once one copy is not enough, and today it is ([decision 0018](../adr/0018-one-fixed-copy-on-one-server.md)).

The rule for reading the results was written before the runs: [PREREG-512.md](../../experiments/scaling/PREREG-512.md). Measured on 2026-12-25.

**Setup.** k3s (a small Kubernetes) on GitHub-hosted machines with 4 processors, three repeats of each step, each on its own machine. One API copy: one process, half a processor, 768 MB; at most 3 copies. All models are fakes with set delays, and the shared limit on answers was raised from 4 to 500 so that the API could be loaded at all. "240 users" is 240 people chatting and 240 reading. "Recovered" means that from then on, in every 10 s, 95% of answers begin within 1 s and at most 1% of requests fail.

- **Three fixed copies:** always running. The baseline.
- **Processor rule:** 1 to 3 copies, aiming at 60% of a copy's processor.
- **Answers rule:** 1 to 3 copies, aiming at 15 answers in progress per copy.

## Short answers, load jumps from 30 to 240 users

An answer takes about 2.7 s. One copy carries about 120 users.

| | Three fixed copies | Processor rule | Answers rule |
|---|---|---|---|
| Recovered after (limit 90 s) | 5, 5, 5 s | 5, 55, 35 s | 25, 25, 25 s |
| Copy-minutes in the 3 minutes after the jump | 9.0, 9.0, 9.0 | 5.5, 6.8, 7.5 | 8.5, 8.5, 8.5 |
| New copies ready after | already there | 34 s; 47 and 93 s; 34 and 64 s | both after 18 to 20 s |
| Answers that began after more than 1 s | none | 0.2, 17.2, 3.1% | 1.5, 5.6, 1.8% |
| Longest wait for an answer to begin | 0.3 to 0.5 s | 1.3, 12.7, 3.5 s | 3.0, 9.6, 3.9 s |
| Failed requests, of about 32,000 a run | 1, 0, 0 | none | none |

The two rows about late answers were not in the plan. They are here because they show what the reader pays.

**What decides.** Both rules recover within 90 s in all three repeats, so the plan takes the one with fewer copy-minutes, and with less than 25% between them the one that needs no extra part. The processor rule used 35, 20 and 12% fewer copy-minutes here and 65% fewer with long answers, and it needs no extra part. It wins on either branch.

**How firm that is**

- A limit of 60 or 120 s gives the same choice. At 60 s it is close: the slowest recovery was 55 s. Below that the answers rule would win.
- The answers rule is the kinder one to readers. It added both copies about 15 s after the jump began. The processor rule saw the jump after about 30 to 45 s, and in two of three repeats it added the third copy only 30 to 45 s after the second.
- The 5 s in the first repeat is a fast machine: one copy almost carried the whole load there until the second came.
- No rule helps in the first 20 s. If answers must never begin late, the copies have to be there before the jump.

## Long answers, load jumps from 15 to 90 users

An answer takes about 21 s, so many are in progress while the processor is nearly idle.

| | Processor rule | Answers rule |
|---|---|---|
| Copies | stayed at 1 | went to 3 |
| 95% of answers begin within | 77, 70, 87 ms | 70, 65, 74 ms |
| Copy-minutes in the 3 minutes after the jump | 3.0, 3.0, 3.0 | 8.5, 8.6, 8.5 |

One copy carried the load, so the two extra copies served nobody. The number of answers one copy carries depends on their length (about 26 short ones, 65 long ones), so no single target fits.

**Stopping one of two copies** with about 30 long answers running on it: no failed request in three repeats (about 7,640 requests each).

## Workers, 100 waiting books

<!-- numcheck: ok: 60% is a setting; 100 books in each of three repeats -->

| | Rule on waiting books (one worker per 20) | Processor rule (60%) |
|---|---|---|
| Workers | 3 | stayed at 1 |
| All books read after | 91, 91, 88 s | 217, 216, 212 s |

The fake embedder only waits, so an idle worker is built into this test. That a real worker is idle too was measured apart ([13% of its processor](../operations/worker-concurrency.md)). More workers help only when the embedder can serve several requests at once, and Ollama with default settings does not.

## The first round of the jump test is not used

It ran the same day with one difference: every simulated reader paused exactly 10 s between questions. Readers who had waited together after the jump then asked together again, every 13 to 14 s.

| | Equal pauses (first round) | Random pauses (used) |
|---|---|---|
| Most questions in one second, average 17 to 19 | 34 to 97 | 28 to 32 |
| How strongly the pattern repeats (0 none, 1 fully) | 0.72 to 0.85 | 0.10 to 0.27 |
| Recovered, three fixed copies | 5, 5, 5 s | 5, 5, 5 s |
| Recovered, processor rule | 165 s, 165 s, never | 5, 55, 35 s |
| Recovered, answers rule | never, 155 s, 25 s | 25, 25, 25 s |

By the same rule the first round chose no signal. The flaw, the change and the way to read the repeat were written down before the repeat ran, and the repeat was to decide whatever it showed. It also says something about real use: a crowd that acts in step, such as a class told to start now, can bring the waves back.

## What fixed and automatic copies cost

<!-- numcheck: ok: calculated shares of a day, not measured -->

Automatic copies are cheaper as long as quiet hours need fewer copies than the peak. Calculated, for one copy in quiet hours and three at the peak, against three all day:

| Price of a copy on the automatic platform, against the fixed host | Automatic is cheaper when the peak lasts less than |
|---|---|
| the same | the whole day |
| 1.5 times | 50% of the day |
| 2 times | 25% of the day |

While one copy carries the peak, one fixed copy is the cheapest of all and there is nothing to add.

## What this does not say

- **Real models, several machines, a real network, prices.** None was tried.
- **How a managed platform behaves.** Here the rule read the processor every 15 s. Cloud Run averages over a minute ([notes](../../experiments/scaling/platforms.md)), so expect it to be slower.
- **Sizes for another setup.** The 120 users belong to half a processor and these fakes. The choice of signal should depend less on the machine (our own judgement), because the reason is general: under load an API copy runs out of processor, and a worker does not.

## Run it again

Start the workflow "Scaling trial" by hand: `gh workflow run scaling-trial.yml -f mode=steps` for everything (about 20 minutes, nine jobs side by side), `-f mode=steps-fast` for the jump with short answers. Data: `experiments/scaling/results/steps/`. Runs 51785458706 (first round, long answers, workers; commit 6302520) and 51788058140 (the repeat; commit 58a849e).
