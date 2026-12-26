# Ingestion failure modes

What happens to an ingestion job when something goes wrong, and the test that proves it. The job's row in Postgres decides what is true; the message in Redis only tells a worker to look at that row ([ADR 0019](../adr/0019-celery-and-the-job-row-decides.md)).

The tests are in [apps/worker/tests](../../apps/worker/tests), with real Postgres and Redis containers and a fake embedder that can fail on purpose. They run in the default CI test job. Those in `test_worker_process.py` start real worker processes and kill or stop them; they need Linux, because Celery has no process pool on Windows.

| Failure | Expected behaviour | Test |
| --- | --- | --- |
| Worker killed mid-job, another worker running (or started later) | About a minute later a worker returns the job to the queue. It runs again from the start: every chunk once, none without a vector. A job whose worker is alive but slow is left alone. | `test_the_job_of_a_killed_worker_finishes_on_another` (`test_worker_process.py`) |
| Only the process of one job killed, for example for using too much memory | The worker goes on with the next job. The lost one returns to the queue in the same way as above. | `test_a_worker_goes_on_after_its_job_process_is_killed` (same file) |
| Worker killed while other jobs wait | The waiting jobs start at once on another worker; only the interrupted ones wait for the check. | `test_waiting_jobs_do_not_wait_for_a_killed_worker` (same file) |
| A job that loses its worker again and again | After 3 starts it is `failed` with `the worker was killed; ...`, so one bad book cannot take down worker after worker. Starts that ended in a transient error count too; starts cut off by a planned stop do not. | `test_a_job_that_keeps_killing_its_worker_fails` (`test_repair.py`) |
| Worker told to stop with jobs running | Each unfinished job is `queued` again and the stopped start does not count ([shutdown](shutdown.md)). | `test_a_stop_returns_every_running_job_and_all_run_again` (`test_worker_process.py`) |
| A run was cut off halfway | The next run deletes its sections and chunks and embeds again: no duplicates, status `succeeded`. | `test_a_run_cut_off_halfway_leaves_partial_chunks_and_the_next_completes_them` (`test_ingest_failures.py`) |
| Redis is away or silent during an upload | The upload is accepted after at most 2 s, without a message. A worker sends the message once Redis is back. | `test_uploads_are_accepted_while_redis_is_away_and_send_again_when_it_is_back`, `test_an_upload_does_not_wait_long_for_a_redis_that_never_answers` (in [apps/api/tests/test_upload_queue.py](../../apps/api/tests/test_upload_queue.py)) |
| Redis restarts while a book is processed | The running book is not disturbed; waiting books are processed afterwards. | `test_jobs_survive_a_restart_of_redis_during_an_upload` (`test_worker_process.py`) |
| Redis loses everything | Every waiting book gets a new message; running books go on. | `test_jobs_survive_a_redis_that_lost_everything` (same file) |
| A worker starts before Redis | It waits and connects when Redis is there. | `test_a_worker_that_starts_before_redis_works_when_it_is_there` (same file) |
| A job runs longer than Celery's re-delivery time (1 hour by default) | Celery hands the message out a second time; the second copy is dropped, because the row says `running`. | `test_a_job_longer_than_the_redelivery_time_runs_once` (same file) |
| Two messages for one job | The job runs once. The embedder is called once per batch, not twice. | `test_two_messages_for_one_job_run_it_once` (`test_ingest_failures.py`) |
| Two jobs for one book | They never overlap, and both finish. The second may start about half a minute late. | `test_two_jobs_for_one_book_never_overlap_and_both_finish` (same file) |
| A run was given up and goes on later, for example after its machine was frozen | It cannot write to the job any more, and stops. | `test_a_run_that_was_given_up_cannot_write_to_the_newer_run`, `test_a_run_stops_when_another_has_taken_its_book` (same file) |
| Embedder fails transiently (connection error, timeout, HTTP 5xx or 429) | The job goes back to `queued` with `retrying after ...` and runs again after 3 s, then after 9 s: at most 3 starts. Then `succeeded` with no duplicate or missing chunks. | `test_transient_embedder_failures_back_off_then_succeed` (same file), `test_a_failed_run_starts_again_after_a_wait` (`test_worker_process.py`) |
| Transient error that never clears | After the third start the job is `failed` with the error text. | `test_a_transient_error_that_never_clears_fails_after_the_retries` (`test_ingestion.py`) |
| Qdrant is killed while a book's vectors are copied there (only with `VECTOR_STORE=qdrant`) | The copy is tried again for up to 10 minutes and goes on where it stopped; nothing is embedded again. | `test_an_upload_waits_for_a_qdrant_killed_during_the_copy` ([test_vector_copy.py](../../apps/worker/tests/test_vector_copy.py)) |
| Qdrant loses its data during the copy | The count at the end is too low, and the copy starts over. | `test_an_upload_notices_a_qdrant_that_was_emptied_during_the_copy` (same file) |
| Postgres is killed or restarted during the copy | As for a killed Qdrant. | `test_an_upload_waits_for_a_postgres_that_goes_away_during_the_copy` (same file) |
| Worker killed during the copy | As for any killed worker. The next run removes the vectors that the first had written. | `test_a_worker_killed_while_it_copies_vectors_leaves_nothing_behind` (`test_worker_process.py`) |
| Qdrant stays away for over 10 minutes | The run counts as a transient error: `queued` again, at most 3 starts. | `test_a_qdrant_that_stays_away_costs_one_attempt` (`test_vector_copy.py`) |
| Qdrant loses its data after the upload, for example its disk (only with `VECTOR_STORE=qdrant`) | Until it is repaired, answers can miss passages. Every 5 minutes a worker compares Qdrant with Postgres and copies what is missing. | `test_a_worker_refills_an_emptied_qdrant_and_ends_its_check_when_it_stops` (`test_worker_process.py`) |
| A book is deleted while Qdrant is away | Its vectors stay behind and are never shown. The same check removes them. | `test_a_pass_puts_right_every_kind_of_difference_and_leaves_the_rest` ([test_vector_check.py](../../apps/worker/tests/test_vector_check.py)) |
| Qdrant is away during that check | The check ends without a result. If none finishes for 30 minutes, an alert fires ([runbook](runbook.md#vectorindexcheckstale)). | `test_a_qdrant_that_comes_back_empty_after_an_outage_is_filled` (`test_vector_check.py`) |
| The check cannot put one book right | It goes on with the others and reports the number that is left; an alert fires after 15 minutes. | `test_one_bad_book_is_counted_and_does_not_stop_the_others` (same file) |
| Embedder fails permanently (HTTP 4xx, bad value) | The job is `failed` at once and runs exactly once; `error` holds the exception type and message. `GET /ingestion-jobs/{id}` returns both. | `test_a_permanent_embedder_error_fails_once_and_the_api_shows_why` (`test_ingest_failures.py`) |
| Unreadable PDF | `failed` at once, not retried. | `test_a_bad_pdf_fails_at_once_without_retrying` (`test_ingestion.py`) |
| A running job makes no progress for an hour (`stuck_job_minutes`) | It is `failed` with `stuck: no progress ...`. A page read or a chunk embedded counts as progress. | `test_a_live_run_fails_only_when_it_makes_no_progress` (`test_repair.py`) |
| A job waits for hours behind others | Nothing: it keeps its place, however long it takes. | `test_a_waiting_job_with_a_message_is_left_alone_however_old` (same file) |
| The reader deletes the book while it is queued or processed | The delete goes through at once and takes the job with it. The worker stops at its next write for that book, logs one line at INFO, does not retry, and leaves no rows. | the tests in [test_delete_during_ingestion.py](../../apps/worker/tests/test_delete_during_ingestion.py) |

## How a lost job is found

- **A run holds a lease on its book:** a key in Redis that expires after 40 seconds and that the run renews every 10. A job marked `running` without a lease has lost its worker ([lease.py](../../apps/worker/src/book_rag_worker/lease.py)).
- **One check repairs everything** ([repair.py](../../apps/worker/src/book_rag_worker/repair.py)). Every 15 seconds one of the workers compares the unfinished rows with the queue and the leases. A waiting job without a message is sent again, and a running job without a lease goes back to the queue.
- **It acts only on what looks wrong twice in a row.** A message may be on its way, and when a laptop wakes from sleep every lease has expired until its run renews it.

Known gap: with no worker running, nothing is repaired. The first worker to start does it.

## How a gap in Qdrant is found

- **The check compares numbers first.** It asks Qdrant and Postgres how many chunks each finished book has, and looks closer only where they differ ([vector_check.py](../../apps/worker/src/book_rag_worker/vector_check.py)). A book that is still being uploaded is left to its upload.
- **It is a program of its own,** started by a worker at its start and every 5 minutes. All workers together run one at a time.
- **It needs no lock against uploads and deletes.** The repair compares the ids of the chunks and reads Qdrant before Postgres, so whatever Postgres does not know by then is left over from a deleted chunk.

Known gap: the right number of vectors but the wrong ones. No failure is known that causes it while Qdrant is in use. It can happen when a book is uploaded again while the app searches in Postgres, so a [full comparison](runbook.md#filling-qdrant-from-postgres) belongs to every switch to Qdrant.
