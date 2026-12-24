# How it works

What the app does from an uploaded PDF to a cited answer, checked against the code on `main`. These pages say **how**. For **why**, see the [decision records](../adr/README.md); for measured results, the [benchmarks](../benchmarks/README.md); for running it, [docs/operations](../operations/).

1. [Upload a book](upload.md): slow work, done in the background.
2. [Ask a question](question.md): answered while the reader watches.
3. [Running and scaling](running-and-scaling.md): what is shared, what is limited, and what gives way first.

A pull request that changes one of these flows updates its page.

## In short

A reader uploads a book as a PDF. The app cuts its text into passages (*chunks*) and stores each one with a *vector*: a list of numbers that captures its meaning. For a question, it searches the chunks by meaning and by keyword, keeps the best few, and has a language model answer from them, citing book, section and page. If no chunk fits well enough, it says so and does not call the model.

## The parts

The picture is in the [README](../../README.md#architecture).

| Part | What it does | Runs | Talks to |
|---|---|---|---|
| Browser | Shows the page, holds the open chat, sends requests | reader's machine | web app, API |
| Web app | Serves the page and signs people in | server | Postgres (accounts) |
| API | Checks who is asking, takes uploads, answers questions | server, one process by default | Postgres, file store, Redis, models |
| Worker | Turns a PDF into searchable chunks. It has no web address: work reaches it only through the queue | server, one by default | Postgres, file store, embedder |
| Postgres | Books, chunks, vectors, both search indexes, accounts and the upload queue | server | |
| File store | The uploaded PDFs (S3 API) | server | |
| Redis | Two shared counts: questions per user, and answers in progress | server | |
| Embedder | Turns text into a vector | model server | |
| Reranker | Reads the question together with each chunk and scores the fit. Optional, off by default | model server | |
| Answer model | Writes the answer | model server | |

The page's JavaScript calls the API directly from the browser, not through the web app. Every model sits behind an interface, so a fake, a local server or another machine can stand in ([ADR 0003](../adr/0003-model-provider-interfaces.md)).

## Who may see what

- The web app signs a reader in and gives the browser a signed token that lasts 15 minutes. The browser sends it with every API request, and the API checks the signature against the web app's public keys ([ADR 0006](../adr/0006-better-auth.md)).
- Every book has one owner, and every query is filtered by the owner in the token. Someone else's book gives the same "not found" as one that does not exist, so ids cannot be probed.
- In development mode only, a request without a token may name its user in a header.

## Another way in

An agent or editor can search the same books through a local [MCP server](../mcp.md). It uses the same search as the chat, and leaves writing the answer to the agent.
