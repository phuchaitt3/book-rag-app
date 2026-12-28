# Book RAG

Ask questions about PDFs and get answers with citations to the section and page. Tested first on Vietnamese books.

> Work in progress. This is the rebuild of a [university project](https://github.com/phuchaitt3/book-rag) (v1).

## What it does

Create an account, upload a PDF, wait while it is processed, then pick one or more of your books (up to 10) and ask.

![A question about a book, the answer, and the sources below it with section and page](docs/images/ask.png)

*The running app with its default settings on 2026-12-27. This question was picked because the answer is right; the default model got most of the others wrong (below).*

**How an answer is made:**

1. An upload is cut into short passages, each stored with its section and page.
2. A question is searched in two ways at once: by meaning, and by keyword for names and exact phrases. The two lists are merged and the best 6 passages are kept.
3. A language model writes the answer from those passages, and the passages are shown under it as sources.
4. If nothing fits well enough, the app says so and does not ask the model.

**What to know before relying on it:**

- **A source shows where to look, not that the answer is right.** The app does not check that a passage supports the sentence that cites it.
- **The default model is very small and often answers wrongly.** While making the picture above, 8 simple questions about that book gave 2 right answers, 1 half right and 5 wrong; for example, it swapped the mallets and the balls of the Queen's croquet game. That is a quick try, not a measurement, which is still to be done ([#287](https://github.com/phuchaitt3/book-rag-app/issues/287)). `LLM_MODEL` sets a larger model ([Configuration](#configuration)).
- **With the default settings it seldom notices that a book does not hold the answer:** it refused 18 of 136 such questions (13.2%, 95% interval 8.5 to 20.0). With the optional reranker, which needs an NVIDIA GPU, it refused 55 of 68 (80.9%, 70.0 to 88.5) ([details](docs/how-it-works/question.md#answer-or-say-not-found)).
- **Chats are not saved.** Reloading the page starts an empty one ([#397](https://github.com/phuchaitt3/book-rag-app/issues/397)).

An AI agent or editor can search the books too, through a small local program, the [MCP server](docs/mcp.md).

## Where to read next

This page covers what the app does, the goals, the parts, what is finished and how to run it. To understand how the app behaves and why it is built this way, read in this order:

1. [How it works](docs/how-it-works/README.md): the parts, what is stored and the main choices, on one page.
2. The detail pages: [uploading a book](docs/how-it-works/upload.md), [asking a question](docs/how-it-works/question.md), and [running and scaling](docs/how-it-works/running-and-scaling.md).
3. [Decision records](docs/adr/README.md): the options and trade-offs behind each choice.
4. [Benchmarks](docs/benchmarks/README.md): the measurements behind the numbers.

## Goals and priorities

This is a portfolio project built to show production-grade engineering, so **scalability and operability come before features**. These are the targets; [Status](#status) says what is built and [How far it scales](#how-far-it-scales) what is measured. When two choices conflict, the order is:

1. **Scales without redesign:** target a stateless API behind autoscaling compute, pooled database connections, an index strategy for vector search, and slow work (ingestion) kept off the request path.
2. **Measured, not assumed:** target answer quality tracked with an evaluation set in CI, and performance claims backed by numbers.
3. **Reproducible:** one command runs it locally, pre-commit runs the same lint and type checks as CI (CI also runs tests and builds), and the deploy configuration is in git.
4. **Portable:** plain Postgres and containers, so no single vendor is required. Vendor-specific tooling is adopted only when it earns its place.
5. **Features** follow, in small reviewed pull requests.

## Learning goal

This project is also how its author is learning system design. Each architecture choice is written up as an [architecture decision record](docs/adr/README.md): the options, the trade-offs, the reasoning, and the next step as load grows. The process is in [docs/design](docs/design/README.md).

## Stack

| Layer | Tech |
|---|---|
| Web | Next.js 16 (App Router), TypeScript, Tailwind CSS |
| API | FastAPI, Pydantic settings, SQLAlchemy 2 (async) |
| Data | PostgreSQL (books, texts, every vector) |
| Vector search | Qdrant, a copy that Postgres can refill |
| Queue and shared counts | Redis (upload queue with Celery; questions per user, answers in progress) |
| File store | any S3-compatible store, for the uploaded PDFs |
| Monitoring | Prometheus metrics, Grafana dashboard, alert rules, OpenTelemetry traces (Jaeger) |
| Tooling | uv workspace, pnpm workspace, ruff, mypy (strict), pytest, GitHub Actions |

## Layout

```
apps/web        Next.js frontend
apps/api        FastAPI backend
apps/worker     background worker: turns an uploaded PDF into searchable chunks
packages/rag    RAG core (pure Python, unit-tested)
infra/          database image, setup and checks for a server
docs/           how it works, decision records, benchmarks, operations
evals/          evaluation set and scoring, run in CI
experiments/    scripts and raw results behind the benchmarks
```

## Architecture

Every part in the picture exists and runs locally; nothing is hosted yet. Decisions behind it: [docs/adr/](docs/adr/). How an upload and a question run through it, step by step: [how it works](docs/how-it-works/README.md).

```mermaid
flowchart LR
    U["<b>Browser</b>"]
    subgraph server["Server side (Docker Compose)"]
        W["<b>Next.js web</b><br/>page, sign-in"]
        A["<b>FastAPI API</b><br/>uploads, questions"]
        Q[("<b>Redis</b><br/>queue, limits")]
        K["<b>Worker</b><br/>processes books"]
        subgraph stores["Stored data"]
            DB[("<b>PostgreSQL</b><br/>accounts, books, chunks")]
            V[("<b>Qdrant</b><br/>vectors")]
            S[("<b>File store</b><br/>PDFs")]
        end
    end
    subgraph models["Model servers"]
        E["<b>Embedder</b><br/>text to vectors"]
        R["<b>Reranker</b><br/>re-orders results (optional)"]
        L["<b>LLM</b><br/>writes the answer"]
    end
    U -->|load page, sign in| W
    U <-->|upload, ask / answer| A
    A -->|add job| Q
    Q -->|take job| K
    W -->|accounts| stores
    A -->|save PDF and book, search| stores
    K -->|read PDF, save chunks and vectors| stores
    A -->|embed question, re-order, write answer| models
    K -->|embed chunks| E
```

The diagram groups boxes by where they run. An arrow to a group means the caller uses the parts named on the arrow, not always every box in the group.

- **Browser:** the page's JavaScript calls the API directly. The web app serves the page and signs people in, but questions and answers do not pass through it. The API reads the web app's public keys to check each signed token, and streams the answer back as it is written.
- **Worker:** a separate process (`apps/worker`) that parses, chunks and embeds a book; one runs today and more can run.
- **Stored data:** Postgres holds accounts, books and chunks and keeps the original vectors. Qdrant holds a copy of the vectors and each chunk's search words, and serves both searches.
- **Redis:** the upload queue, and two shared counts: questions per user and answers in progress.
- **Models:** the API uses all three, the worker only the embedder. Each sits behind a provider interface and is a fake, Ollama or a hosted service.

An answer is built from hybrid retrieval (vector search, [ADR 0020](docs/adr/0020-vector-search-in-qdrant.md), plus BM25 keyword search, [ADR 0023](docs/adr/0023-keyword-search-in-qdrant-by-default.md), both in Qdrant), an optional cross-encoder rerank step (bge-reranker-v2-m3 served by Hugging Face TEI; local runs only so far, [ADR 0009](docs/adr/0009-reranker-local-tei-service.md)), and a streamed LLM reply that cites book, section and page. Every model sits behind an interface, so local, test and production runs differ only in configuration.

**The reranker is off by default**, because it needs an NVIDIA GPU to be fast enough; `pnpm stack:up:rerank` starts the stack with it. Without it, the app catches few of the questions a book does not answer ([how often, with and without](docs/how-it-works/question.md#answer-or-say-not-found)).

## How far it scales

Every figure comes from one machine at a time, never from a hosted copy. What can be copied, what is shared and what gives way first: [running and scaling](docs/how-it-works/running-and-scaling.md).

| Part | Measured so far | Next step |
|---|---|---|
| API | One process is at its edge at about 160 people chatting plus 160 reading, because its processor is full. Two containers do about 1.5 times the work of one (models faked, one laptop, 60 s per step; [load test](docs/benchmarks/load-test.md)) | Add a copy when one uses more than 60% of its processor ([ADR 0018](docs/adr/0018-one-fixed-copy-on-one-server.md)); the app does not report that use yet ([#595](https://github.com/phuchaitt3/book-rag-app/issues/595)). Five copies fit the database's connection limit |
| Answer model | The first limit with real models: a local Ollama fails most questions when far more arrive than it can answer. A shared limit of 4 answers at once turns those failures into a quick "try again" ([load test](docs/benchmarks/load-test.md)) | A hosted model, with its own limit ([ADR 0013](docs/adr/0013-hosted-answer-model-first.md)) |
| Embedder | One Ollama server gets no faster with more requests at once, so more workers do not finish uploads sooner ([measured](docs/operations/worker-concurrency.md)) | Compare servers that embed several texts together ([#579](https://github.com/phuchaitt3/book-rag-app/issues/579)) |
| Search | Every target met at 1,000,000 synthetic chunks: 95% of searches within 146 ms (1,500 searches per case, 2 runs; [results](docs/benchmarks/qdrant-ships.md), keyword search still in Postgres) | With keyword search in Qdrant: chats over ten books of 2,500 chunks hold 5 searches a second, where 20 are wanted ([results](docs/benchmarks/qdrant-keyword.md)) |
| Upload queue | 200 very short test jobs a second in three of three repeats ([results](docs/benchmarks/queue-compare.md)) | None needed yet |
| Large uploads | Not tested under load. The API holds each PDF, up to 50 MB, in memory | Pass the file on in pieces ([#594](https://github.com/phuchaitt3/book-rag-app/issues/594)) |

Postgres, Qdrant, Redis and the file store run as one copy each, so the app stops or loses a function when one of them does ([what happens then](docs/how-it-works/running-and-scaling.md#what-can-be-copied-and-what-is-shared)). Not measured: the whole app with many users and real models.

## Status

| Area | State |
|---|---|
| Skeleton: monorepo, Docker Compose, health checks, CI, pre-commit | done |
| Provider interfaces (LLM, embedder, reranker) with fake, Ollama and TEI providers | done |
| Database schema and migrations | done |
| Upload, PDF parsing and chunking, ingestion worker | done; one real run with bge-m3 on a 338-page Vietnamese PDF ([results](docs/benchmarks/e2e-real-model.md)) |
| Hybrid retrieval and streamed, cited answers (API) | done; the reranker runs locally (TEI in Compose), not yet in a hosted setup; on that PDF, over 208 questions, it lifts Hit@1 from 62.5% (95% CI 55.8–68.8) to 84.1% (78.8–88.9) ([results](docs/benchmarks/e2e-real-model.md#re-measurement-after-the-bm25-parameter-fix-436)) |
| Abstain on questions the book does not answer (fixed reply, no model call, `abstained` flag, metric) | done; with the reranker, the default 0.6929 score threshold (F1-chosen on a dev half, #428) refuses 80.9% of 68 unanswerable questions (95% interval 70.0 to 88.5) and wrongly refuses 4.8% of 104 answerable ones (2.1 to 10.8) on a held-out test half ([results](docs/benchmarks/abstain.md)) |
| LLM-as-judge for answer quality (local model, rubric, repeat consistency) | built; **unvalidated** until the 40-row human labelling sheet is filled in and compared ([note](docs/benchmarks/judge.md)) |
| Web: upload with progress, streaming chat with citation chips | done; checked once by hand against the running Compose stack on 2026-12-09 (commit `7c031e3`, a laptop, bge-m3 and the default `qwen2.5:0.5b-instruct`, #370): a 10-page text PDF cut from a book (the cut file has no bookmarks) uploaded, the progress bar ran through ingestion, one question streamed a full answer, and six citation chips appeared, the first pointing to the page that holds the fact asked. One manual local run on a short PDF, not an automated test (#231); answer quality, speed and section names are not checked |
| Evaluation set and CI eval job | CI job done (`.github/workflows/eval.yml`); **eval in CI:** deterministic harness with fake providers, no model, no paid API; plumbing/regression scores, not model quality; baseline (n=6 answerable, 7 questions): citation hit 100.0%, cited-answer hit 50.0%, token F1 0.8333 (n=6); the job fails when a score drops below `evals/baseline.json` ([note](docs/benchmarks/answer-eval.md)) |
| Sign-in with email and password, per-user libraries | built (Better Auth, [ADR 0006](docs/adr/0006-better-auth.md)); automated tests cover the tokens and that one user cannot reach another's books; checked with two users and real uploads in the running app on 2026-12-23 ([#410](https://github.com/phuchaitt3/book-rag-app/issues/410)); no password reset or email verification yet ([#443](https://github.com/phuchaitt3/book-rag-app/issues/443)) |
| Scaling: stateless API, shared limits in Redis, upload queue, load tests | done on one machine ([How far it scales](#how-far-it-scales)); nothing adds copies by itself |
| Monitoring: metrics, service levels, alert rules, runbook, tracing | done for local runs ([service levels](docs/operations/slo.md), [runbook](docs/operations/runbook.md)) |
| Hosted demo | not online yet; the setup for one server is ready and was checked on a test machine ([hosting](docs/operations/hosting.md), [#23](https://github.com/phuchaitt3/book-rag-app/issues/23)) |

The milestone plan and open work are tracked in this repository's pull requests and issues.

## Run locally

Requires Docker and pnpm. [uv](https://docs.astral.sh/uv/) is needed only for the checks below.

**Ollama in Compose (simplest).** An add-on file runs Ollama with the stack and downloads the two models (about 1.5 GB, once per machine; they stay in the `ollama-models` volume). The API and the worker wait for the download, so the first start takes a few minutes:

```sh
pnpm stack:up:ollama        # CPU, works on any machine
pnpm stack:up:ollama:gpu    # adds the NVIDIA GPU (Docker with the NVIDIA runtime)
```

It publishes no port, so an Ollama already on your machine does not clash. With it you do not install or start Ollama yourself: use these commands instead of `pnpm stack:up` below (`pnpm stack:down` stops it too). The rest of this section is for your own Ollama.

**Or your own Ollama.** The base stack does not start Ollama: the API and the worker expect it on port 11434 of your machine. Without it, processing a book and answering a question fail. Install [Ollama](https://ollama.com) and pull the models:

```sh
ollama pull bge-m3                  # embeddings
ollama pull qwen2.5:0.5b-instruct   # answers (the default LLM_MODEL)
```

or run the official image (add `--gpus all` for an NVIDIA GPU; after a reboot, `docker start ollama`). This route assumes Docker Desktop: on Linux, containers cannot reach a port published on `127.0.0.1` through `host.docker.internal`.

```sh
docker run -d --name ollama -p 127.0.0.1:11434:11434 -v ollama-models:/root/.ollama ollama/ollama@sha256:ccc42bcd3d5fcf7ab0d532b300382154e1a4da56fc666bdb313b78ebdd912754
docker exec ollama ollama pull bge-m3
docker exec ollama ollama pull qwen2.5:0.5b-instruct
```

Then start the stack:

```sh
pnpm stack:up      # databases, file store, worker, API on :8000, web on :3000 (all in Docker)
pnpm stack:down    # stop and remove everything (books, accounts and PDFs are kept in Docker volumes)
pnpm stack:dev     # same as up, in the foreground with hot reload (docker compose watch)
```

A one-shot `migrate` service creates the database tables before the API and worker start; run `docker compose run --rm migrate` to apply new migrations to an existing volume. A second one, `auth-migrate`, creates and updates the sign-in tables. `pnpm stack:up` runs both by itself. If you start only the web app against an existing database, run `docker compose run --rm auth-migrate` first; without its tables, sign-in fails.

The ports answer on this machine only (`127.0.0.1`), not on your network: the stack has a public database password, a file store with no login, and an API that accepts a user name without a sign-in.

**Shared model volumes.** The downloaded models are in two volumes with fixed names, `ollama-models` and `tei-models` (the reranker). Every Compose project on the machine uses the same two, and so does the `docker run` command above, so a second stack (`docker compose -p <name> …`) downloads no models. The database, the vectors in Qdrant and the uploads stay separate per project.

- Compose warns that the volume "already exists but was created for project …". This is expected.
- A second stack may start while the first is still downloading. When Ollama starts, it deletes files that belong to no model, but the pinned version (0.40.17) leaves files younger than about an hour alone (tested: kept at 55 minutes, deleted at 65). Only a download that takes longer than that could lose a finished part; starting the stack again downloads it.
- Do not use `docker compose down -v`. Tested with Compose 5.8.1: it leaves a shared volume alone when another project created it or a container still uses it, but the project that created it deletes the models for every stack, and `-v` always deletes that project's database and uploads. Other Compose versions may not have this protection.
- To keep the models safe from `-v` in every project, create the volumes by hand before the first start: `docker volume create ollama-models` and `docker volume create tei-models`. Compose 5.8.1 does not delete a volume it did not create.
- To delete the models on purpose, stop every stack that uses them, then `docker volume rm ollama-models tei-models`.
- Volumes named `<project>_ollama-models` or `<project>_tei-models` are left from before the names were fixed. Nothing uses them; remove them with `docker volume rm` to free the space.

The home page shows whether the API is reachable. `GET /healthz` is liveness; `GET /readyz` also checks the database.

**Scanned pages.** Image-only pages are read with Tesseract by default. It is in the worker image; a worker run outside Docker needs the `tesseract` binary with the `vie` pack, or a PDF with an image-only page fails. Set `PAGE_READER=none` to skip those pages, or `ollama` to read them with a vision model on the host's Ollama; [what each reader measured](docs/benchmarks/page-readers.md#choosing-a-reader).

**Tracing.** To see where one slow answer spent its time, start Jaeger (`docker compose -f compose.observability.yaml up -d jaeger`), run the API with `OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:4318`, ask a question, and open http://127.0.0.1:16686. The span tree and an exported example trace are in [docs/operations/tracing.md](docs/operations/tracing.md).

## Checks

```sh
uv sync
uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest
pnpm lint:web && pnpm typecheck:web && pnpm build:web
pnpm test:web      # needs an empty Postgres of its own in AUTH_TEST_DATABASE_URL
```

**Database tests use a real Postgres, and queue tests a real Redis.** Tests that touch SQL (migrations, search, chat, books, worker ingestion) start a throw-away container of the app's own database image ([infra/db](infra/db/Dockerfile): pgvector and pg_textsearch; built on first use) through testcontainers; they are not mocked. CI runs them in the default `uv run pytest` job on GitHub's runners (which have Docker) with no Postgres service configured, so a new SQL test needs no CI change. A pull request that changes only documentation ([scripts/docs_only.py](scripts/docs_only.py) decides) runs just the tests that read the documentation; every other pull request, and every push to `main`, runs the full suite. The log of a full run ends with its 40 slowest tests; look there first when CI gets slower. CI runs four tests at a time, so a test must not depend on a quick answer from a busy machine; add `-n 4 --dist worksteal` to `uv run pytest` to do the same locally. Locally, Docker must be running or these tests error. Copy the `postgres()` fixture in `apps/api/tests/test_migrations.py` for a new one. Only embedders, rerankers and LLMs are faked.

### Supply-chain checks

`.github/workflows/security.yml` runs on pull requests, on pushes to `main` and weekly:

- **codeql**: CodeQL static analysis (default queries) for Python and JavaScript/TypeScript, reported to code scanning.
- **images**: builds the API, worker and web images without pushing them, scans each with Trivy (full report as SARIF to code scanning; the job fails only on a fixable CRITICAL vulnerability, and on a pull request only when it changes a Dockerfile, a dependency manifest or lockfile, or this workflow, so that a newly published fix does not block unrelated work; push and weekly runs always check), and uploads a CycloneDX SBOM per image as a workflow artifact (`sbom-api`, `sbom-worker`, `sbom-web`).
- **dependency-review**: on pull requests, fails on newly added dependencies with a known vulnerability of high severity or above. It runs only once the repository variable `DEPENDENCY_GRAPH` is `true`, which needs the owner to enable Settings > Advanced Security > Dependency graph first.

Every job has least-privilege `permissions:` and every action is pinned by commit SHA.

### Pre-commit

The same checks run on every commit (ruff, ruff format, mypy, and web lint and typecheck when `apps/web` changes), and CI runs them on all files.

```sh
uv tool install pre-commit
pre-commit install
pre-commit run --all-files    # run by hand
```

## Configuration

Settings are read from environment variables. Copy [.env.example](.env.example) to `.env` (git-ignored) to override the defaults; the Docker Compose stack works without it. The table holds the settings most setups need; `.env.example` has more.

| Variable | Default | Meaning |
|---|---|---|
| `ENVIRONMENT` | `production` (Compose sets `development`) | Runtime environment name. In `development` and `test` the API also accepts a request without a token that names its user in the `X-Dev-User` header (scripts use it); in any other value that header is ignored and a request without a valid token is 401. Each book has one owner and a caller sees only their own books: another user's book is 404, not 403 |
| `AUTH_ISSUER` | unset (no token is accepted) | API only: the web app's public address, the same value as `BETTER_AUTH_URL`. The API accepts only tokens issued by it |
| `AUTH_JWKS_URL` | `<AUTH_ISSUER>/api/auth/jwks` | API only: where it reads the public keys that check a token, when it reaches the web app at another address (as in Compose) |
| `BETTER_AUTH_URL` | none, required by the web app | Web app only: the address the browser uses. Any host other than `localhost`, `127.0.0.1` or `[::1]` counts as hosted, and the web app then refuses unsafe sign-in settings; see [Hosting the sign-in](#hosting-the-sign-in) |
| `BETTER_AUTH_SECRET` | none, required by the web app (Compose sets a local-only value) | Web app only: at least 32 random characters, for example from `openssl rand -base64 32`. Hosted, a shorter value and the Compose value are refused |
| `AUTH_CLIENT_IP_HEADER` | unset; required when hosted | Web app only: the header your own proxy sets with the visitor's address. Unset, no such header is trusted and all visitors share one sign-in limit |
| `AUTH_SIGN_UP` | `open` locally, `closed` when hosted | Web app only: whether visitors can create an account. Existing accounts can always sign in |
| `MCP_OWNER_ID` | `dev-user` | Whose books the MCP server reads: a user id (it has no login; every query is filtered by this id) |
| `LOG_FORMAT` | `text` | Log format of the API and the worker: `text` (plain, for local work) or `json` (one JSON object per line with `timestamp`, `level`, `logger`, `message` and, where known, `request_id`, `book_id`, `job_id`). Every API response carries `X-Request-ID` (the caller's, or a generated one); errors the API raises are `application/problem+json` (RFC 9457) with the same `request_id`. With tracing on, JSON log lines also carry `trace_id` |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | unset (tracing off) | OTLP/HTTP collector for traces, for example `http://127.0.0.1:4318` (Jaeger from `compose.observability.yaml`). Unset: no tracer provider or exporter is created. API and worker; see [docs/operations/tracing.md](docs/operations/tracing.md) |
| `DATABASE_URL` | local Compose Postgres (`postgresql+asyncpg://...`) | Async SQLAlchemy connection URL |
| `REDIS_URL` | API: unset; worker: `redis://127.0.0.1:6379/0` (Compose sets both) | The Redis with the upload queue and the shared limits. Without it the API counts in its own process, and uploads wait until a worker finds them; the worker needs it. Compose publishes no port for its Redis, which has no login, so a worker outside Docker needs a Redis of its own |
| `VECTOR_STORE` | `qdrant` | API and worker, the same value for both: where vectors are searched. `postgres` needs no Qdrant; it is the way back, and it serves programs outside Docker, such as the [MCP server](docs/mcp.md). Before returning to `qdrant`, [fill it](docs/operations/runbook.md#filling-qdrant-from-postgres) |
| `QDRANT_URL` | `http://127.0.0.1:6334` (Compose sets its own) | API and worker: Qdrant's gRPC port, used with `VECTOR_STORE=qdrant`. Compose publishes no port for its Qdrant, which has no login, so a program outside Docker needs `VECTOR_STORE=postgres` or a Qdrant of its own |
| `WEB_CONCURRENCY` | `1` | API processes in one container. Keep 1 where a platform can add containers; before raising it, read [docs/operations/api-processes.md](docs/operations/api-processes.md) |
| `SHUTDOWN_DRAIN_TIMEOUT` | `20` | Seconds the API waits at shutdown for answers still streaming before it closes its pools; see [docs/operations/shutdown.md](docs/operations/shutdown.md) |
| `LLM_PROVIDER`, `LLM_MODEL` | `ollama`, `qwen2.5:0.5b-instruct` | API only: who writes the answers. `openai` means any server with an OpenAI-compatible API, at `LLM_BASE_URL` with `LLM_API_KEY` |
| `EMBEDDING_PROVIDER` | `ollama` | API and worker, the same value for both: who embeds books and questions. `cloudflare` uses its hosted `bge-m3` with `CLOUDFLARE_ACCOUNT_ID` and `CLOUDFLARE_API_TOKEN`, and Ollama when that fails ([ADR 0021](docs/adr/0021-hosted-embeddings-with-local-stand-in.md)) |
| `ANSWER_LIMIT` | `4` | API only: answers in progress at once, over all API copies that share a Redis; `0` turns the limit off. 4 was measured for Ollama on one laptop graphics card, so set it again for another model server; `pnpm stack:up:ollama` without a graphics card uses 1 ([ADR 0015](docs/adr/0015-shared-limit-on-answers-in-progress.md)) |
| `CHAT_RATE_LIMIT` | `30` | API only: questions one user may ask per minute; `0` turns the limit off |
| `MAX_UNFINISHED_BOOKS` | `3` | API only: books one user may have waiting or being processed; the next upload gets 429. `0` turns the limit off. The number is a judgement, not a measurement ([docs/how-it-works/running-and-scaling.md](docs/how-it-works/running-and-scaling.md#two-limits-on-questions-one-on-uploads)) |
| `WORKER_CONCURRENCY` | `1` | Worker only: uploaded books one worker processes at once, each in its own process. More helps only when the embedding service answers several requests at once, which Ollama with default settings does not; read [docs/operations/worker-concurrency.md](docs/operations/worker-concurrency.md) |
| `EMBED_BATCH_SIZE` | `1` | Worker only: chunks sent to the embedding service in one request. With Ollama a question waits for the whole request in front of it, and larger requests are no faster; measure again for another embedding service ([ADR 0017](docs/adr/0017-one-chunk-per-embedding-request.md)) |
| `SHUTDOWN_TIMEOUT` | `20` | Worker only: seconds the running ingestion jobs may take to finish after SIGTERM; those still running are returned to the queue |
| `CORS_ORIGINS` | `["http://localhost:3000"]` | Origins allowed to call the API (JSON list) |
| `NEXT_PUBLIC_API_URL` | `http://localhost:8000` | API address the web app calls (set in `apps/web/.env.local`) |

Never commit `.env` files or keys.

### Hosting the sign-in

When `BETTER_AUTH_URL` is not a local address, the web app and its `auth:migrate` step stop with an error until these are set:

1. `BETTER_AUTH_SECRET`: your own random value of at least 32 characters.
2. `AUTH_CLIENT_IP_HEADER`: a header that holds exactly one address and that your proxy always overwrites. If the proxy passes on a value the visitor sent, a password guesser can look like a new visitor on every try.

Leave `ENVIRONMENT` unset for the API, or set it to `production`. New accounts are closed by default: to make the first one, set `AUTH_SIGN_UP=open`, create it, then remove the setting and restart.

Sign-in is limited per visitor (3 tries in 10 seconds) and per account (10 failed tries, then a wait of 10 minutes). A browser that has signed in to the account before is counted apart, so someone guessing the password does not lock its owner out there. `compose.yaml` is for local use only: its passwords are public. The setup for a server is `compose.hosted.yaml`, which sets all of this: [docs/operations/hosting.md](docs/operations/hosting.md).

### Books from before accounts

Books uploaded before accounts existed belong to `dev-user`, so a signed-in user does not see them. Create an account in the web app, then move them once:

```bash
docker compose exec db psql -U bookrag -c 'SELECT id, email FROM auth."user"'
docker compose run --rm api python -m book_rag_api.move_books --to <id>
```

If you use the MCP server, set `MCP_OWNER_ID` to the same id.

## Contributing and documentation

- [CONTRIBUTING.md](CONTRIBUTING.md): workflow, checks and branch naming
- [docs/adr/](docs/adr/): architecture decision records
- [SECURITY.md](SECURITY.md): reporting a vulnerability

## License

[MIT](LICENSE)
