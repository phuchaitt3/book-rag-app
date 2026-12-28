# How long does one user wait behind another user's books? (#550)

**Result.** With at most 3 unfinished books per user, a second user's book was ready after 3.2 s instead of 16.0 s, behind a user who sent 20 books. With nobody in front it took 1.0 s.

| | Books in front | Seconds until the second user's book was ready: median (all 3 runs) |
|---|---|---|
| Nobody in front | 0 | 1.03 (0.95, 1.03, 1.05) |
| No limit (before) | 20 | 15.99 (15.25, 15.99, 17.78) |
| Limit of 3 (after) | 3; the other 17 were refused | 3.23 (3.05, 3.23, 3.61) |

**What it shows.** Books are processed in the order they came, so the wait grows with the number of books in front. The limit caps how many of those can belong to one person.

**What it does not show.** The seconds themselves: the embedder is fake (0.1 s per chunk, 2 chunks per book), so real books take far longer. For scale, one real 338-page book took 202 s on a laptop graphics card ([one run](e2e-real-model.md)); at that speed 20 such books in front mean over an hour, 3 mean about ten minutes (calculated, not run). It also says nothing about whether 3 is the right number.

**Setup.** The product's own API, queue and worker (one job at a time) in one process, with a throw-away Postgres in Docker. The worker was off while the first user sent 20 uploads and the second user sent one, then started; the time runs from there. Three rounds, the order reversed in the second. Laptop, Intel processor with 12 threads, held at 99% (no turbo), Docker with 4.1 GB; no graphics card used. Commit `11b6c94`. Raw results: [wait.json](../../experiments/upload-limit/results/wait.json).

**Run it again** (about a minute, needs Docker): `uv run python experiments/upload-limit/wait.py`
