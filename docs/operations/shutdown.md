# Shutdown and client disconnects

How the API and the worker behave on a deploy, a scale-in or a closed browser tab (#228). Both exit with status 0.

## Client disconnect (chat)

When the client closes the connection mid-answer, the server cancels the response. The chat generator catches the cancellation, which closes the model stream, so the model call stops and no more tokens are generated or billed. Each one is counted in `chat_client_disconnects_total` (served at `/metrics`). A steady rise means users leave before answers finish: look at the latency panels first.

## API (SIGTERM)

1. The server stops accepting new connections.
2. The lifespan shutdown marks the process as draining (`/readyz` answers 503) and waits up to `SHUTDOWN_DRAIN_TIMEOUT` seconds (default 20) for answers still streaming.
3. It logs a warning with the number of streams still running if the time ran out, then closes the database pool.

Set uvicorn's `--timeout-graceful-shutdown` to the same value, or higher, so the server does not cut streams before the lifespan waits for them, and keep both under the platform's termination grace period (Kubernetes: 30 s by default). The API image's start command sets `--timeout-graceful-shutdown` to `SHUTDOWN_DRAIN_TIMEOUT` plus 5 s (25 s by default; a fractional value is rounded down first), so the two stay tied; if you raise the drain timeout, keep that sum under the platform's grace period. Docker's own default is 10 s, so `compose.yaml` gives the API 30 s. With several API processes in one container, see [api-processes.md](api-processes.md).

## Worker (SIGTERM or Ctrl+C)

The ingestion queue is Procrastinate on Postgres ([ADR 0004](../adr/0004-ingestion-queue-in-postgres.md)). On SIGTERM the worker:

1. takes no new job;
2. lets the running jobs (one by default, see [worker-concurrency.md](worker-concurrency.md)) finish for up to `SHUTDOWN_TIMEOUT` seconds in all (default 20);
3. cancels each job still running, sets its `ingestion_jobs` row back to `queued` (with an error text saying it was interrupted) and returns the queue job to `todo` at once, without backoff;
4. closes its pools and exits 0.

Keep the platform's grace period above `SHUTDOWN_TIMEOUT` plus a few seconds. Docker's own default is 10 s, so `compose.yaml` gives the worker 30 s.

Another worker (or the restarted one) picks the job up and runs it again; a re-run replaces what the interrupted run stored, so nothing is duplicated, and the book stays unsearchable until the latest job succeeds. A shutdown retry does not count as a failure.

SIGKILL, an out-of-memory kill or a power loss gives the worker no chance to do this. Another worker notices after about a minute and returns its jobs to the queue ([failure modes](failure-modes.md)). With no other worker, that happens when the next one starts.

On Windows only Ctrl+C reaches the worker (SIGTERM is not delivered to Python there); the same code path runs. Tests set the stop event directly and send no signal.
