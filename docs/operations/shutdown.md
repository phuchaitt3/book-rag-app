# Shutdown and client disconnects

How the API and the worker behave on a deploy, a scale-in or a closed browser tab (#228). Both exit with status 0.

## Client disconnect (chat)

When the client closes the connection mid-answer, the server cancels the response. The chat generator catches the cancellation, which closes the model stream, so the model call stops and no more tokens are generated or billed. Each one is counted in `chat_client_disconnects_total` (served at `/metrics`). A steady rise means users leave before answers finish: look at the latency panels first.

## API (SIGTERM)

1. The server stops accepting new connections.
2. The lifespan shutdown marks the process as draining (`/readyz` answers 503) and waits up to `SHUTDOWN_DRAIN_TIMEOUT` seconds (default 20) for answers still streaming.
3. It logs a warning with the number of streams still running if the time ran out, then closes the database pool.

Set uvicorn's `--timeout-graceful-shutdown` to the same value, or higher, so the server does not cut streams before the lifespan waits for them, and keep both under the platform's termination grace period (Kubernetes: 30 s by default). The API image's start command sets `--timeout-graceful-shutdown` to `SHUTDOWN_DRAIN_TIMEOUT` plus 5 s (25 s by default; a fractional value is rounded down first), so the two stay tied; if you raise the drain timeout, keep that sum under the platform's grace period. Docker's own default is 10 s, so `compose.yaml` gives the API 30 s. With several API processes in one container, see [api-processes.md](api-processes.md).

## Worker (SIGTERM)

The worker takes its jobs from a Celery queue in Redis and runs each in a process of its own ([ADR 0019](../adr/0019-celery-and-the-job-row-decides.md)). On SIGTERM it:

1. takes no new job;
2. lets the running jobs (one by default, see [worker-concurrency.md](worker-concurrency.md)) go on for `SHUTDOWN_TIMEOUT` seconds in all (default 20);
3. tells the process of each job still running to stop. That process sets the `ingestion_jobs` row back to `queued`, with an error text saying it was interrupted, and gives up its hold on the book; the message returns to the queue;
4. exits 0.

Keep the platform's grace period above `SHUTDOWN_TIMEOUT` plus a few seconds. Docker's own default is 10 s, so `compose.yaml` gives the worker 30 s. A stop with a job running takes the whole `SHUTDOWN_TIMEOUT`, also when the job ends sooner: Celery does not cut the wait short (seen in one trial run with Celery 5.7.0).

Another worker (or the restarted one) picks the job up and runs it again; a re-run replaces what the interrupted run stored, so nothing is duplicated, and the book stays unsearchable until the latest job succeeds. The interrupted start does not count towards the three a job may have.

SIGKILL, an out-of-memory kill or a power loss gives the worker no chance to do this. Another worker notices after about a minute and returns its jobs to the queue ([failure modes](failure-modes.md)). With no other worker, that happens when the next one starts.

On Windows the worker is for development only: it runs one job at a time, and SIGTERM does not reach Python there. How Ctrl+C ends a running job has not been tested. A job cut off that way is returned like one of a killed worker.
