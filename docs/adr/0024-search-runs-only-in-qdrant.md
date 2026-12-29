# 0024: Search runs only in Qdrant; the Postgres search and its settings are removed

**Status:** Accepted   **Date:** 2026-12-29
**Decided by:** owner   **Confidence:** medium
**Supersedes in part:** the way back to Postgres in [ADR 0020](0020-vector-search-in-qdrant.md) (vectors) and [ADR 0023](0023-keyword-search-in-qdrant-by-default.md) (keywords).

## Context

Both searches ran in Qdrant by default, and each kept a setting that moved it back to Postgres. Two search paths meant two sets of tests, a keyword index written on every upload, and two ways to run the app. The vector setting also served programs outside Docker, such as the [MCP server](../mcp.md), because Qdrant has no login and its port is not published.

## Options considered

- **Remove both Postgres searches.** One path to run and test. Going back needs a database downgrade and an older version.
- **Remove only the keyword search, keep vectors in Postgres as an option.** The MCP server keeps running outside Docker, at the price of a second vector path.

## Decision

Search runs only in Qdrant, and both settings are gone. The MCP server runs inside the API container, next to the stores it reads. Postgres stays the source of truth: it keeps texts and vectors and makes the search words, so Qdrant can be refilled from it.

## Why

A server that reads the stores belongs next to them, and publishing a store that has no login to reach it from outside would be worse. The owner took passing tests as enough to say the switch of ADR 0023 had run cleanly (2026-12-29); there is no real traffic to run it against.

## Consequences

- A Qdrant outage stops search. There is no second path.
- Going back means `alembic downgrade 0011`, which rebuilds the keyword index, then the older version ([runbook](../operations/runbook.md#going-back-to-a-version-that-searches-in-postgres)).
- A stack that searched in Postgres fills Qdrant before upgrading ([runbook](../operations/runbook.md#moving-an-existing-stack-to-qdrant)).
- `pg_textsearch` stays in the database image, because migrations 0009 and 0012 need it.

## Change log

- 2026-12-29: accepted ([#625](https://github.com/phuchaitt3/book-rag-app/issues/625)).
