# 0021: On the server, Cloudflare's hosted bge-m3 embeds books and questions, and the local model stands in

**Status:** Accepted   **Date:** 2026-12-27
**Decided by:** the owner (a hosted service for books, [#23](https://github.com/phuchaitt3/book-rag-app/issues/23)); agents (this service, and the stand-in)   **Confidence:** medium
**Issue:** [#23](https://github.com/phuchaitt3/book-rag-app/issues/23)   **Measurement note:** [embedding-servers.md](../benchmarks/embedding-servers.md), "Same answers"

## Context

The chosen server has two processors and no graphics card. On an ARM test machine like it, the local model takes about 16 s a passage, so a book of 600 passages takes about 2.7 hours (calculated), and a question asked meanwhile waits behind the passage in work ([measured](../operations/hosting.md#measured)). The owner chose a hosted embedding service for this and wants free services only.

A question must be embedded by the same model as the books. Another model means embedding every stored book again and measuring the search quality again.

## Options considered

- **Cloudflare Workers AI, `bge-m3`.** The model the app already uses. Free up to 10,000 units a day, about 25 books of 600 passages (calculated). Search then depends on an outside service, and the text of books and questions leaves the server.
- **The local model on the server.** No outside service and no limit, and the text stays. Too slow for books, see above.
- **Prepare books on the laptop and restore them on the server.** Works today, free and private, but only for the first fill.
- **A hosted service with another model.** Not compared: it would need every book embedded again and a new quality measurement.

For the times when the service fails or the free amount is used up:

- **The local model stands in.** Needs matching vectors, and about 1.3 GB of memory, which the server has.
- **Refuse the question.** Simpler, and saves the memory, but search stops for the rest of the day once the free amount is gone.
- **Search by keywords only.** No memory, but another search quality that nobody has measured.

## Decision

The hosted copy embeds books and questions with Cloudflare's `bge-m3`. When a request fails for any reason, the local `bge-m3` answers it, and goes on answering for 60 s before the service is asked again. Everywhere else the local model stays the default.

## Why

- **The vectors match.** On the 208 seen test questions the search finds the right passage for 182 with either model and with any mix of the two; none was lost. The lowest cosine between the two vectors of a text is 0.9997. So stored books stay valid, and one book may hold vectors of both.
- **It is fast enough.** 192 passages took 10 s in requests of 32 (one run from the laptop, 2026-12-27).
- **The stand-in costs memory the server has to spare**, and keeps search working through an outage or a used-up day.

What would change the answer: vectors that no longer match (Cloudflare may change how it runs the model without telling us), an end of the free amount, or books whose text must not leave the server. `EMBEDDING_PROVIDER=ollama` with `EMBED_BATCH_SIZE=1` is the way back and needs no book embedded again.

## Consequences

- Good: a book no longer waits for the server's processors.
- Bad: the text of every book and question goes to Cloudflare. It [says](https://developers.cloudflare.com/workers-ai/platform/data-usage/) it does not keep it or train on it.
- Bad: a wrong or expired key does not stop anything. The app gets slow. A metric and an alert rule report it ([where to look](../operations/hosting.md#is-the-local-model-standing-in)), but nothing sends a message yet ([#23](https://github.com/phuchaitt3/book-rag-app/issues/23)).
- Bad: a question can wait up to 8 s for a service that hangs before the local model starts, once a minute in each process.
- Neutral: a book sends 32 passages per request instead of one ([0017](0017-one-chunk-per-embedding-request.md)). The stand-in still gets them one at a time.
- Neutral: the match was checked once. Repeat it if search gets worse, with the command in [embed_same.py](../../experiments/load/embed_same.py).

## Change log

- 2026-12-27: first version ([#23](https://github.com/phuchaitt3/book-rag-app/issues/23)).
- 2026-12-27: measured on the ARM test machine: 691 passages ready in 20.7 s, one run ([figures](../operations/hosting.md#measured)). The decision is unchanged ([#23](https://github.com/phuchaitt3/book-rag-app/issues/23)).
