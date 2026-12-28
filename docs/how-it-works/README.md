# How it works

What the app does from an uploaded PDF to a cited answer, checked against the code on `main`. These pages say **how**. For **why**, see the [decision records](../adr/README.md); for measured results, the [benchmarks](../benchmarks/README.md); for running it, [docs/operations](../operations/).

Nothing is hosted yet: the app runs only on a developer's own machine.

1. [Upload a book](upload.md): slow work, done in the background.
2. [Ask a question](question.md): answered while the reader watches.
3. [Running and scaling](running-and-scaling.md): what is shared, what is limited, and what gives way first.

A pull request that changes one of these flows updates its page.

## In short

A reader uploads a book as a PDF. The app cuts its text into passages (*chunks*) and stores each one with a *vector*: a list of numbers that captures its meaning. For a question, it searches the chunks by meaning and by keyword, keeps the best few, and has a language model answer from them, citing book, section and page. If no chunk fits well enough, it says so and does not call the model; with the default settings this check [catches few such questions](question.md#answer-or-say-not-found).

## The parts

The picture is in the [README](../../README.md#architecture). "Server" below means the server side; today it is all one machine.

| Part | What it does | Runs | Talks to |
|---|---|---|---|
| Browser | Shows the page, holds the open chat, sends requests | reader's machine | web app, API |
| Web app | Serves the page and signs people in | server | Postgres (accounts) |
| API | Checks who is asking, takes uploads, answers questions | server, one process by default | Postgres, Qdrant, file store, Redis, models, web app (public keys) |
| Worker | Turns a PDF into searchable chunks. It has no web address: work reaches it only through the queue | server, one by default | Postgres, Qdrant, Redis, file store, embedder |
| Postgres | Books, chunks, vectors, the keyword index kept as a fallback, accounts and the record of every upload job | server | |
| Qdrant | Searches by meaning, over a copy of the vectors | server | |
| File store | The uploaded PDFs (S3 API) | server | |
| Redis | The upload queue, and two shared counts: questions per user, and answers in progress | server | |
| Embedder | Turns text into a vector | model server | |
| Reranker | Reads the question together with each chunk and scores the fit. Optional, off by default | model server | |
| Answer model | Writes the answer | model server | |

The page's JavaScript calls the API directly from the browser, not through the web app. Every model sits behind an interface, so a fake, a local server or another machine can stand in ([ADR 0003](../adr/0003-model-provider-interfaces.md)).

The default models are `bge-m3` as the embedder and `qwen2.5:0.5b-instruct` as the answer model, both served by Ollama. The reranker, when it is switched on, is `bge-reranker-v2-m3`.

## Who may see what

- The web app signs a reader in and gives the browser a signed token that lasts 15 minutes. The browser sends it with every API request, and the API checks the signature against the web app's public keys ([ADR 0006](../adr/0006-better-auth.md)).
- Every book has one owner, and every query is filtered by the owner in the token. Someone else's book gives the same "not found" as one that does not exist, so ids cannot be probed.
- Wrong passwords are limited per account: after 10 failed tries there is a wait of 10 minutes. A browser that has signed in to the account before is counted separately, so a stranger who keeps guessing does not lock the owner out there.
- There is no password reset or email check yet ([#443](https://github.com/phuchaitt3/book-rag-app/issues/443)).
- In development mode only, a request without a token may name its user in a header.

## What is stored

- **In Postgres, for each book:** its owner, its sections, its chunks (text, page, section and vector), its upload jobs, and the text read from scanned pages.
- **In Qdrant:** a copy of each vector with the ids of its chunk and book, and nothing else. It can be filled again from Postgres.
- **In the file store:** the PDF itself.
- **Accounts** are in the same Postgres, in a separate schema (a named group of tables) that the web app manages.

The app's tables in Postgres, with the main columns only:

```mermaid
erDiagram
    books ||--o{ sections : "has"
    books ||--o{ chunks : "is cut into"
    books ||--o{ ingestion_jobs : "is processed by"
    books ||--o{ page_reads : "has scanned pages read into"
    sections |o--o{ chunks : "contains"
    books {
        uuid id PK
        text owner_id "the one user who may see it"
        text title
    }
    sections {
        uuid id PK
        uuid book_id FK
        uuid parent_id FK "the section it sits in"
        text title
    }
    chunks {
        uuid id PK
        uuid book_id FK
        uuid section_id FK
        text text "the passage"
        int page
        vector embedding "for search by meaning"
        tsvector tsv_bi "the word list"
    }
    ingestion_jobs {
        uuid id PK
        uuid book_id FK
        text status "queued, running, succeeded or failed"
    }
    page_reads {
        uuid book_id PK, FK
        int page PK
        text reader PK
        text reader_version PK
        text text "read from the scan"
    }
```

- **A line** joins two tables; the forked end means "many". One book has many chunks, and each chunk belongs to one book.
- **PK** (primary key) marks what identifies a row. **FK** (foreign key) marks a column that holds the id of a row in another table.
- **`tsv_bi`** is the list of words in the chunk, which both keyword indexes are built from.
- **Not shown:** the account tables, which the web app manages, and the copy of the vectors in Qdrant.

The tables are defined in [`models.py`](../../apps/api/src/book_rag_api/models.py). A pull request that changes a table or a link between tables updates this picture.

Deleting a book removes its database record first, and everything Postgres holds for that book goes with it. Its vectors in Qdrant and the PDF in the file store are deleted after that. The reader does this with the "Delete" button beside the book, which asks first and cannot be undone. It also works while the book is being processed ([what the worker does then](upload.md#when-something-fails)).

## The choices that shape it

The [decision records](../adr/README.md) hold the options and trade-offs. These are the ones to read first:

- **One database holds the truth.** Books, chunks, vectors and the record of every upload job are all in Postgres, so there is one system to back up, and a book and its chunks cannot drift apart ([ADR 0002](../adr/0002-postgres-pgvector-hybrid-search.md)).
  - The search by meaning runs in Qdrant, over a copy. Postgres fell short in chats over ten large books, and better index settings fix that up to 500,000 chunks but not at 1,000,000. Qdrant met every target there ([results](../benchmarks/qdrant-ships.md)). The price is a second store that can fall behind, so a worker compares the two every 5 minutes ([ADR 0020](../adr/0020-vector-search-in-qdrant.md)).
  - The upload queue is in Redis, because that holds a higher job rate ([ADR 0014](../adr/0014-ingestion-queue-in-redis.md)). It can be rebuilt from Postgres at any time ([ADR 0019](../adr/0019-celery-and-the-job-row-decides.md)).
- **Slow work has its own process.** Turning a PDF into chunks takes minutes, so the worker does it and the API stays free to answer ([ADR 0004](../adr/0004-ingestion-queue-in-postgres.md)).
- **The API remembers nothing between requests.** The browser holds the chat, the token says who is asking, and Redis holds the shared counts. Any copy of the API can therefore take any request ([chat history](question.md#chat-history), [ADR 0015](../adr/0015-shared-limit-on-answers-in-progress.md)).
- **Accounts live in the app's own database,** not with a sign-in company: no fee per user, and nothing to move later ([ADR 0006](../adr/0006-better-auth.md)).
- **No answer is better than an invented one.** A question whose best chunk fits badly is refused before the model is called. This works well only with the reranker, which is off by default ([how, and how often](question.md#answer-or-say-not-found)).
- **Nothing is cached.** Every question is computed from the start, even one asked a minute ago. A cache pays only when questions repeat, and without real readers nobody knows how often they do ([ADR 0016](../adr/0016-no-cache-in-the-app-yet.md)).

## Another way in

An agent or editor can search books through a local [MCP server](../mcp.md), a small program that offers the search as a tool. It uses the same search as the chat, and leaves writing the answer to the agent.

It has no sign-in, so it searches the books of one fixed user. By default that is `dev-user`, not your account: your own books are not found until `MCP_OWNER_ID` is set to your user id ([how to find it](../../README.md#books-from-before-accounts)).

## How quality is checked

- **On code changes:** a CI job asks a small set of questions using fake models. It catches a broken search or citation step, but says nothing about how good a real model's answers are ([answer evaluation](../benchmarks/answer-eval.md)).
- **With the real search models:** separate runs measure whether the right passage is found, and whether the app refuses questions the book does not answer ([benchmarks](../benchmarks/README.md), [refusing](../benchmarks/abstain.md)).
- **Not measured yet:** how good the default answer model's answers are ([#287](https://github.com/phuchaitt3/book-rag-app/issues/287)).
