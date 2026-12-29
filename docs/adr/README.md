# Architecture decision records

Records of choices that are costly to reverse. Each states the context, the options, the decision, the reasoning and its consequences. *Accepted* means decided and in use; *Planned* means decided but not built yet.

Agents decide the architecture and record it here, following the `workflow:adr` skill; the owner may overrule. An ADR is short (about two pages), starts with the decision, and is `Accepted` in the PR that merges it ([process](../design/README.md)). Records written before 2026-11-27 link a study note and a review issue; those are history.

| # | Decision | Status | Decided by |
|---|---|---|---|
| [0001](0001-monorepo-uv-pnpm.md) | Monorepo with a uv workspace and a pnpm workspace | Accepted | owner |
| [0002](0002-postgres-pgvector-hybrid-search.md) | PostgreSQL with pgvector and full-text search, no separate vector database | Accepted; vector part superseded by 0020 | agents |
| [0003](0003-model-provider-interfaces.md) | Every model sits behind a provider interface | Accepted | agents |
| [0004](0004-ingestion-queue-in-postgres.md) | Ingestion queue in Postgres (Procrastinate), no Redis | Superseded by 0014 | agents |
| [0005](0005-application-first-then-evals.md) | Build the application first, then improve the RAG logic against an eval set | Accepted | agents |
| [0006](0006-better-auth.md) | Better Auth, with users in our own Postgres | Accepted | agents |
| [0007](0007-api-web-contract.md) | The web app learns the API's shape from a generated OpenAPI file | Accepted | agents |
| [0008](0008-qdrant-vector-search-experiment.md) | Qdrant vector-search experiment, exit criteria fixed before any run | Rejected | agents |
| [0009](0009-reranker-local-tei-service.md) | The reranker runs locally as a TEI service; production hosting is decided at deployment | Accepted | owner (local only), agents (details) |
| [0010](0010-metrics-endpoint-prometheus.md) | The API serves Prometheus metrics at /metrics; retrieval reports through an observer | Accepted | agents |
| [0011](0011-bm25-in-postgres-stored-statistics.md) | The full-text leg ranks with BM25 computed in Postgres from stored per-book statistics | Superseded by 0012 | agents |
| [0012](0012-bm25-design-comparison.md) | The keyword leg ranks with pg_textsearch, in one shared index over all books | Superseded by 0023 | owner, agents |
| [0013](0013-hosted-answer-model-first.md) | The first deployment pays a vendor per question for the answer model | Accepted | agents (vendor and spending: owner) |
| [0014](0014-ingestion-queue-in-redis.md) | The ingestion queue moves to Redis | Accepted | owner |
| [0015](0015-shared-limit-on-answers-in-progress.md) | One shared limit on answers in progress, with a short wait before refusing | Accepted | agents |
| [0016](0016-no-cache-in-the-app-yet.md) | The app caches nothing yet; a measured repeat rate reopens the question | Accepted | agents (no stored answers: owner) |
| [0017](0017-one-chunk-per-embedding-request.md) | Uploads and questions keep sharing one embedding server; an upload sends one chunk per request | Accepted | owner |
| [0018](0018-one-fixed-copy-on-one-server.md) | One fixed copy of each part on one server first; a busy processor is the signal for more API copies, waiting books for workers | Accepted | agents (host and spending: owner) |
| [0019](0019-celery-and-the-job-row-decides.md) | Celery carries the upload queue, and the job row in Postgres decides | Accepted | owner (Celery), agents |
| [0020](0020-vector-search-in-qdrant.md) | Vector search moves to Qdrant, a copy that Postgres can rebuild | Accepted | owner (Qdrant, plan), agents |
| [0021](0021-hosted-embeddings-with-local-stand-in.md) | On the server, Cloudflare's hosted bge-m3 embeds books and questions, and the local model stands in | Accepted | owner (hosted service), agents |
| [0022](0022-keyword-search-in-qdrant.md) | Keyword search moves to Qdrant, next to the vectors | Rejected: failed #618's test | owner (try it first), agents |
| [0023](0023-keyword-search-in-qdrant-by-default.md) | Keyword search runs in Qdrant by default, Postgres stays as the fallback | Accepted | owner, agents |
| [0024](0024-search-runs-only-in-qdrant.md) | Search runs only in Qdrant; the Postgres search and its settings are removed | Accepted | owner |

## Template for new records

About two pages, change log excluded. A small decision (a lint tool, a naming rule) needs only Context, Decision, Why and the change log. One decision per record. Once a record is accepted it is frozen: a changed decision is a new ADR that supersedes it, and the old record is not edited to follow the code or a later ADR. The only edits are a typo or broken link, the `Superseded by NNNN` status line, and a dated clarification of wording that was unclear when written, each with a change-log line ([docs/design/README.md](../design/README.md), "Accepted ADRs are frozen").

```markdown
# NNNN: <the decision, in a few words>

**Status:** Proposed | Accepted | Planned | Superseded by NNNN | Rejected   **Date:** YYYY-MM-DD
**Decided by:** agents | owner   **Confidence:** high | medium | low
**Study note** (optional): [docs/design/NNNN-<slug>.md](../design/NNNN-<slug>.md)

## Context
The forces, stated neutrally: the problem, requirements with numbers (marked measured or estimated, with the date), constraints.

## Options considered
Each real option in two to four lines: what it is, its main pro and con.

## Decision
One to three sentences.

## Why
Why this option beat the others, and the assumptions that would change the answer.

## Consequences
Good, bad and neutral; follow-up decisions; known gaps as one line with an issue link; the next step as load grows (one line each).

## Change log
Dated one-line entries, newest last, each with the issue or PR that caused it.
```
