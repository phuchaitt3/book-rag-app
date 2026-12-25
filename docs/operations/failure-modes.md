# Ingestion failure modes

What happens to an ingestion job ([ADR 0004](../adr/0004-ingestion-queue-in-postgres.md)) when something goes wrong, and the test that proves it. Unless a row says otherwise, the tests are in [apps/worker/tests/test_ingest_failures.py](../../apps/worker/tests/test_ingest_failures.py) (testcontainers Postgres, the fake embedder's injected errors) and run in the default CI test job.

| Failure | Expected behaviour | Test |
| --- | --- | --- |
| Worker killed mid-job, another worker running (or started later) | About a minute after the last sign of life of the killed worker, the other one returns the job to the queue. It runs again from the start: every chunk once, none without a vector. A job whose worker is alive but slow is left alone. | `test_the_job_of_a_killed_worker_finishes_on_another` (in [test_killed_worker.py](../../apps/worker/tests/test_killed_worker.py), which kills a real process) |
| A job that loses its worker again and again | After 3 starts it is `failed` with `the worker was killed; ...`, so one bad book cannot take down worker after worker. Starts that ended in a shutdown or a transient error count too. | `test_a_job_that_keeps_killing_its_worker_fails` (same file) |
| Worker killed and no worker left | The job stays `running` with half the vectors. The next worker to start recovers it. Its sweep may first fail a job without progress for `stuck_job_minutes` (`stuck: no progress ...`); the recovery still returns that job to the queue. | `test_a_job_the_sweep_failed_first_is_still_recovered` (same file) |
| A failed job's book is uploaded again | The new job replaces the partial rows. | `test_a_killed_worker_leaves_partial_chunks_and_a_new_run_completes_them` |
| Same job delivered again to a new worker after a kill | The second run deletes the first run's sections and chunks and embeds again: no duplicates, status `succeeded`. | `test_a_stalled_job_picked_up_again_by_a_new_worker_finishes_cleanly` |
| Embedder fails transiently (connection error, timeout, HTTP 5xx or 429) | Job goes back to `queued` with `retrying after ...`, the queue waits with exponential backoff, at most `MAX_RETRIES` (2) retries; then `succeeded` with no duplicate or missing chunks. | `test_transient_embedder_failures_back_off_then_succeed` |
| Transient error that never clears | After the retries the job is `failed` with the error text. | `test_a_transient_error_that_never_clears_fails_after_the_retries` (in `test_ingestion.py`) |
| Embedder fails permanently (HTTP 4xx, bad value) | Job is `failed` at once, `error` holds the exception type and message, the queue runs it exactly once. `GET /ingestion-jobs/{id}` returns both. | `test_a_permanent_embedder_error_fails_once_and_the_api_shows_why` |
| Unreadable PDF | `failed` at once, not retried. | `test_a_bad_pdf_fails_at_once_without_retrying` (in `test_ingestion.py`) |
| Two workers race for one job | Postgres `FOR UPDATE SKIP LOCKED` hands it to one worker; the other finds nothing. The embedder is called once per batch, not twice. | `test_two_workers_racing_for_one_job_run_it_once` |
| Two jobs for one book | The per-book lock runs them one after the other. | `test_two_jobs_for_one_book_both_finish` (in `test_ingestion.py`) |
| Job stuck `queued` or `running` | The sweep fails it; fresh and finished jobs are untouched. | `test_the_sweep_fails_old_unfinished_jobs_only` (in `test_ingestion.py`) |
| The reader deletes the book while it is queued or processed | The delete goes through at once and takes the job with it. The worker stops at its next write for that book, logs one line at INFO, does not retry, and leaves no rows. | the tests in [test_delete_during_ingestion.py](../../apps/worker/tests/test_delete_during_ingestion.py) |

How a dead worker is recognised ([recovery.py](../../apps/worker/src/book_rag_worker/recovery.py)): every worker writes a sign of life to the database every 10 seconds, whatever its jobs are doing. A worker counts as dead after `SHUTDOWN_TIMEOUT` plus 20 seconds without one (40 by default), because a stopping worker sends none while its last jobs finish. Every worker looks for such jobs every 15 seconds and acts only when it finds the same run twice in a row, so a laptop that wakes from sleep does not take its own jobs for lost.

Known gaps:

- A live worker that is frozen, or cut off from the database, for longer than that is taken for dead. Its job then runs twice for a while; the second run replaces the rows of the first, but the job's status can be wrong until it ends. Not tested.
- In `test_ingest_failures.py` the kill is simulated by cancelling the worker task; only `test_killed_worker.py` kills a process.
