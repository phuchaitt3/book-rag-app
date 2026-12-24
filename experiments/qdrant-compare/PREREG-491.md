# Pre-registration: Qdrant against pgvector at up to 1 million chunks (#491)

Written 2026-12-24, before any run of this test. The plan, the cases, the targets and the switching rule are the text of [issue #491](https://github.com/phuchaitt3/book-rag-app/issues/491), filed the same day before its author had read a result of #418. This file repeats what decides the outcome and fixes the details the issue leaves open. Smoke runs (2,000 and 20,000 chunks) only look for bugs and give the expected run time; nothing from them is a result. A target, case or rule changed after a full run of this test has been seen, or because of what #418 shows, makes the affected result exploratory, and the result page says so.

Plan: Opus 5.6, 2026-12-24, not checked by anyone else.

## Question

Should vector search move from Postgres (pgvector) to Qdrant, and from what size? Qdrant would hold vectors, chunk ids and book ids; Postgres keeps everything else. No result changes the app by itself: the owner decides.

## Setup

- **Shared with #418** (`experiments/pgvector-scale`, imported, not copied): data, books, held-back queries, cases, 30 results per search, Postgres and extension versions, machine type (Kaggle CPU, 4 virtual processors, about 32 GB). Sizes: 200,000, 500,000 and 1,000,000 chunks.
- **Both stores in one session, one after the other**, because Kaggle's processor differs between sessions. Two copies: seed 418 measures Postgres first, seed 419 Qdrant first.
- **Postgres arm:** the app's own search code and settings, HNSW index with m 16 and ef_construction 64.
- **Qdrant arm:** v1.20.0, official release, checksum verified, no compression, the same two index values plus the per-book (tenant) index. Text and the owner check come from Postgres, whose vector index is dropped; its vector column stays. Keyword search is the same Postgres code in both arms.
- **Search effort:** Qdrant's `hnsw_ef` is the first of 64, 128, 256 and 512 with mean recall 0.95 in A, B and C on the tuning queries, fixed per size. Postgres keeps what the app ships.

## Cases and measurements

A (one normal book), B (ten normal books) and C (ten books of 2,500 chunks) are judged. D (one book of 100,000 chunks) and F (every book, no filter) are reported only.

Per store and size: recall@30 against an exact scan; p50, p95 and p99 at 5 searches a second for 300 s; the highest rate sustained; memory, file cache and disk; build time; the time until a new 1,000-chunk book is found. At 200,000 chunks also whether the two stores can be kept in step.

A rate step (10, 14, 20, 28, 40, 57, 80, 113, 160, 226, 320 searches a second, 30 s each) holds when p95 of the whole search is at most 300 ms, there are no errors, and at least 95% of the planned searches finish within 31 s. The steps end at the first rate that fails. If 10 fails, the rate is 5 when the run at 5 passed, otherwise 0.

## Targets, for each of A, B and C

Mean recall at least 0.95, p95 of the whole search at most 300 ms at 5 searches a second, no errors.

## Switching rule

Applied per size by `judge_switch` in `compare_lib.py`. A condition counts only if it holds in both copies.

1. **Qdrant qualifies** when it meets all targets and, after the repairs, both stores hold exactly the same ids.
2. **R1, need:** Postgres misses a target that Qdrant meets, in the same case.
3. **R2, capacity:** Qdrant's highest rate is at least 3 times that of Postgres, in the case where Postgres is slowest.
4. If Qdrant qualifies and a reason holds, the cheapest Postgres step for that limit is measured first (smaller vectors, partitioning by book, or index settings). A switch is recommended only if the reason survives it.
5. If the copies disagree, or a size was not measured, that size is not decided.

A faster p95 with both under 300 ms, and less memory or disk alone, are not reasons. The issue explains why, and why 3 times.

## Details fixed here, before any run

- R1 needs the same case in both copies. When two cases tie as slowest for Postgres in R2, the one with the higher Postgres p95 at 5 searches a second counts.
- In the rate steps a search's time counts from its planned start, so a late driver is not hidden. A search still running at 31 s is cancelled and counts in p95 with its age at that moment. After each step the run waits until Postgres is idle.
- "Driver" is the program that sends the searches. Above 90% of one core, measured as its processor time, the rate is "at least". Where that is true of Postgres, R2 is not decided.
- The first 5 held-back queries of each book are for tuning (100 queries per case) and the warm-up (300 searches at 20 a second, discarded); the measured cases use the rest. Case F draws from all held-back queries, as in #418.
- If no search effort reaches 0.95, 512 is used, and the measured recall decides.
- Postgres is restarted before each arm, so that its cache and memory hold only that arm's work, then `VACUUM (ANALYZE)` runs in both arms.
- Qdrant starts empty at each size and is loaded from the program's memory, 500 points at a time, 8 writes at once, each confirmed.
- The client uses gRPC. Both arms read whole chunk rows from Postgres, the unused vector included, because the app does.
- Memory is each store's private memory plus shared memory counted once; the file cache is given next to it.
- Added books are written for real and deleted again, in both arms, as the last step of the arm.
- The kill comes during the last of six writes of a book, after five confirmed ones. Confirmed points that are missing after the restart are reported.

## Changes before the full runs

Made on 2026-12-24 after the first smoke run (2,000 chunks, Qdrant arm only), before any full run and without knowing a result of #418. Decided by Opus 5.6, not checked by anyone else.

1. **Three programs send the rate steps, not one.** The single driver used 96% to 99% of a core in every step that failed (57 to 80 searches a second). Both arms pay its cost, so a store three times as fast could not have shown it, and the test would have favoured Postgres by its design. Each driver sends every third search and keeps the clock of the whole step. "Above 90% of one core" now means the busiest of the three. The 5 searches a second runs keep one driver.
2. **A rate of Qdrant that is only "at least" decides nothing when it is below 3 times that of Postgres.** The rule said this for Postgres only. Without it, a Qdrant rate cut short by the driver would have counted as proof that Qdrant is not fast enough. An "at least" rate of 3 times or more still counts.
3. **Processor time per search is recorded for each store**, with the cores in use on the whole machine, because drivers and stores share four virtual processors. It is reported, not judged.
4. Repairs without effect on the plan: Postgres's memory is read as its own user (it came out as 0), the tool for the file cache is installed, and the rebuild step no longer fails on a vector type.

Added the same day after both smoke runs (2,000 and 20,000 chunks, both arms), again before any full run and without knowing a result of #418. Same author, not checked by anyone else. No case, target or part of the rule changed.

5. **Neither arm loads the unused vector any more** (this replaces the line on whole rows above). Reading it took over half of the sender's time per vector search (17.1 ms with it, 7.6 ms without, at 20,000 chunks). It is the same cost in both arms, hides the difference between the stores, and is to be fixed in the app anyway.
6. **In the rate steps the stores and the senders run on separate physical cores**, two virtual processors each, with one sender per virtual processor, so two senders instead of three. Before, the whole machine was full in nearly every step that failed (3.2 to 3.8 of 4), so the rates measured the shared machine, not a store: both arms stopped at the same or the next rate, and three times could not have shown whatever Qdrant does. "Above 90% of one core" now again tells when a sender is the limit. Each step also records how busy the stores' processors are. The stores get all four back for index builds and the 5 searches a second runs. Rates are therefore lower than a server with four processors for its store would reach. Rejected: marking a step "at least" when the machine is full, which would leave R2 undecided nearly always; and judging by processor time per search, which changes the rule.
7. **Unbroken strings of more than 1,000 bytes are removed from the texts**, as #418 does since its load for the largest size failed on one. No row or vector changes.

Added the same day after the second 20,000-chunk smoke run (both arms, processors split), again before any full run and without knowing a result of #418. Same author, not checked by anyone else. No case, target or part of the rule changed.

8. **The senders open all their connections before the first rate step** (45 each, none on demand; before: 15 kept, up to 30 more opened for one use and closed). Some steps failed with the stores' processors only 55% to 85% busy and the senders below 75%, while Postgres's processor time per search rose by up to 2.3 times in exactly those steps. The suspected cause is that a sender which falls behind opens new connections, whose cost makes it fall further behind. That happens in both arms and measures the connection pool, not a store. Each step now records the connections opened. A 20,000-chunk run with the old setting (`qdrant-smoke-pool`) checks the suspicion. Result (2026-12-24, both runs at 5907b91, Kaggle, 4 processors at 2.20 GHz): the suspicion is **not confirmed**. With the old setting the failed steps opened 62 to 133 connections, with the new one 2 (the test's own), but both reached the same highest rate in five of the six store and case pairs, and in the sixth (Postgres, C) the old setting reached more (57 a second against 40). The new setting stays, because it removes work that belongs to neither store. What matters for the full run holds: in every failed step of the new run a limit is visible, either the stores' processors (1.84 to 1.92 of 2 busy) or the busiest sender (0.97 and 0.99, case A, recorded as "at least"). The sixth pair also shows that one step up or down is within the spread between two runs.
9. **Qdrant's setting for links inside a book is chosen by a trial at the real sizes** (`qdrant-probe`: 200,000 and 1,000,000 chunks, tuning queries only, no Postgres, nothing from it is a result). In case C the smoke run reached a recall of only 0.85 at the highest search effort. Qdrant gives a book links of its own only where one segment holds at least `full_scan_threshold` of its vectors, by default 10,000 KB or 2,500 vectors, so the books of 2,500 chunks, spread over several segments, get none in the full run either. Left as it is, Qdrant could fail a target because of one default. Tried: that default and 500 KB (125 vectors), each with and without Qdrant's `acorn` option for strict filters. Chosen, fixed now: of the settings that reach a mean recall of 0.95 in A, B and C at both sizes, the one with the least Qdrant processor time per search, averaged over the three cases at 1,000,000 chunks; if none reaches it, the one with the highest recall in its worst case. Postgres keeps what the app ships, so this can only favour Qdrant, as the choice of search effort already does; the result page says so.

   Chosen by that rule (2026-12-24, `qdrant-probe` version 2 at 88da2dc, Kaggle, 4 processors at 2.20 GHz, before any full run and without knowing a result of #418): **500 KB, without `acorn`**. Three settings reach 0.95 in A, B and C at both sizes, and this one needs the least Qdrant processor time per search. Qdrant's default without `acorn` fails, at the highest effort too.

   | Setting | Search effort, 200,000 / 1,000,000 | Lowest mean recall, 200,000 / 1,000,000 | Qdrant processor time per search at 1,000,000: A, B, C, mean (ms) |
   |---|---|---|---|
   | default, plain | 512 / 512 | 0.801 / 0.693 (B) | 3.0, 14.5, 7.2, 8.2 (fails) |
   | default, `acorn` | 128 / 128 | 0.966 / 0.958 (B) | 2.4, 23.2, 11.5, 12.4 |
   | **500 KB, plain** | 128 / 256 | 0.960 / 0.984 (B) | 3.6, 17.3, 5.5, **8.8** |
   | 500 KB, `acorn` | 64 / 64 | 0.978 (B) / 0.988 (C) | 6.9, 41.6, 6.6, 18.4 |

   The lower limit makes the index build about 11% longer at 1,000,000 chunks (537 s against 484 s). These are tuning numbers from one run, not results.

## Limits known in advance

- Queries are passages, not user questions, which is easier for a vector index.
- Driver and stores share the machine, and in the rate steps the stores have half of it, so rates are lower than on separate machines.
- Both stores fit in memory; a small server would read more from disk.
- Qdrant runs without compression and on one machine, two of its strengths at much larger sizes.
- Postgres runs with safe-write settings off, Qdrant does not, so load times favour Postgres. They are reported, not judged.
- Both stores may read a whole book exactly instead of using the approximate index. The path used is reported.

## Stop

A copy stops and keeps its results after 10 hours, under 2 GB of available memory or under 5 GB of free disk.
