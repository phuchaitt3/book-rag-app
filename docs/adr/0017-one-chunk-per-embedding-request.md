# 0017: Uploads and questions keep sharing one embedding server; an upload sends one chunk per request

**Status:** Accepted   **Date:** 2026-12-25
**Decided by:** owner   **Confidence:** medium
**Issue:** [#515](https://github.com/phuchaitt3/book-rag-app/issues/515)   **Measurement note:** [uploads-and-questions.md](../benchmarks/uploads-and-questions.md)

## Context

A question must be embedded before its search can start, and the upload worker sends its chunks to the same embedding server. The worker sent 32 chunks per request. Ollama, the server used today, works through an embedding request text by text, so a question waits for the whole request in front of it.

[ADR 0013](0013-hosted-answer-model-first.md) gives the first deployment a vendor's answer model. Where the embedding model runs there is not decided ([#187](https://github.com/phuchaitt3/book-rag-app/issues/187)).

## Options considered

- **Keep 32 chunks per request.** Fewest requests, and best for a server that works on many texts at once. A question can wait 12 s behind one request.
- **Smaller requests.** One setting. Each chunk costs a request and a database write of its own.
- **A second copy of the embedding model, for uploads only.** Uploads and questions no longer queue behind each other, however many uploads run. One more model to run and pay for.
- **Code that makes uploads give way to answers.** Would also help when the answer model shares the graphics card. New code to maintain, for a setup the first deployment does not use.
- **A separate search service.** Search could grow alone. It would still call the same embedding server, so it does not address this wait.

## Decision

Uploads and questions keep sharing one embedding server, and the app is not split further. An upload sends 1 chunk per embedding request instead of 32. Nothing is built to make uploads give way to answers.

## Why

The wait behind a large request happens wherever uploads and questions share an embedding server that works text by text, whatever answers the question. With the embedding server alone (measured 2026-12-25, one minute per size, 69 and 56 questions), 1 chunk instead of 32 cut the p95 wait from 12.2 s to 0.6 s, and the upload speed went from 2.51 to 2.47 chunks per second. Sizes in between waited longer and were no faster.

**This departs from the rule written before the runs.** That rule accepts an option only if no question fails. With both models on one graphics card, 21 of 159 questions still failed with 1 chunk per request, against 25 of 117 with 32. The option is adopted anyway, because the failures that remain come from another cause: while a book uploads, one answer takes about 2.6 times as long (measured), most likely because the answer model shares the card with the upload (inferred). With a vendor's answer model they do not share one.

The decision assumes that the embedding server gains nothing from larger requests, and that few books are uploaded at the same moment.

## When to change it

- **Another embedding server, or a hosted one:** measure the request size again before using it. A server that works on many texts at once may do better with larger requests, and a hosted one adds a network trip for every request (reasoned, not measured). The setting is `EMBED_BATCH_SIZE`.
- **Several uploads at once are normal:** with four, a question's p95 wait was 2.0 s even at 1 chunk per request (measured, 65 questions). The next step is then a second copy of the embedding model for uploads.
- **The answer model shares a graphics card with uploads in a real deployment:** the option of making uploads give way opens again.

## Consequences

- Good: a question no longer waits behind 32 chunks, at the cost of one changed setting.
- Bad: with both models on one card, as in local development, questions during an upload are still slow and some fail. This is a known limit.
- Bad: in the whole app the upload took 24.6% longer (717 s against 575 s for 800 chunks). This comes from one round, so its spread is unknown.
- Neutral: progress is saved after every chunk instead of every 32, which means 32 times as many small database writes.

## Change log

- 2026-12-25: first version ([#515](https://github.com/phuchaitt3/book-rag-app/issues/515)).
