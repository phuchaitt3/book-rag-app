# 0015: One shared limit on answers in progress, with a short wait before refusing

**Status:** Accepted   **Date:** 2026-12-24
**Decided by:** agents   **Confidence:** medium

## Context

Nothing limits how many answers run at once. `CHAT_RATE_LIMIT` counts questions per minute per user, so many users can still have many answers running. The model server works on a fixed number of answers (its slots) and queues the rest without telling anyone. A question in that queue gets an `error` event after 30 s (`llm_idle_timeout`), the same as when the model has stalled.

All API copies send their questions to the same model server, which also embeds each question. Each waiting answer also holds one thread of the API's shared thread pool, which the embedding call needs too.

With 16 slots on one T4, the shipped model gave a median total time of 1.10 s and a p95 first token of 0.68 s at 16 answers in flight ([measured 2026-11-28](../benchmarks/vllm-concurrency-history.md#results-qwen25-05b-2026-11-28-the-model-the-app-ships)). More than 16 was not measured.

## Options considered

**Where to count**

- **Each API process counts alone.** No Redis call, and it keeps working when Redis is down. But the total grows with every copy added, and a fixed share per copy refuses questions on a busy copy while another has places free.
- **One count in Redis for all copies.** Matches the one model server, whatever the number of copies. Costs a Redis call per question, and the places of a copy that crashes must be given back.
- **A gateway in front of the model server.** Counts for every caller, not only this API. One more service to run, for a single caller today.

**What to do when it is full**

- **Refuse at once.** The simplest, and never holds a request. But it refuses a question even when a place is about to free up.
- **Wait for a short, fixed time, then refuse.** Absorbs a small burst. A refused question is told so later.
- **A queue that shows the user's place.** The kindest to the user in a long queue. Needs an order shared by all copies, a new stream event and web work, and it keeps people waiting for a server that is already behind.

## Decision

All API copies share one count of answers in progress, kept in the Redis of [#399](https://github.com/phuchaitt3/book-rag-app/issues/399). When it is full, a question waits a few seconds at most, and only a limited number of questions may wait; every other question gets 503 with `Retry-After` at once.

## Why

The scarce thing is the model server, and there is one for all copies, so the count belongs where all copies see it. Google's SRE book describes refusing with 503 above a set number of requests in flight, and advises a queue of at most half the working places for steady traffic ([Addressing Cascading Failures](https://sre.google/sre-book/addressing-cascading-failures/)). Stripe runs a limit on requests in progress next to its rate limit ([Scaling your API with rate limiters](https://stripe.com/blog/rate-limiters)).

Measured on 2026-12-24 with two API copies and Ollama on a laptop graphics card ([load test](../benchmarks/load-test.md), "Answers in progress"):

- With three times more questions than the model can answer, 80 to 92% of them failed without the limit. With it none failed: the model kept answering at 96% or more of its full speed, and the rest were refused.
- The default limit is 4, the most answers in progress whose first word came within 10 s for 95% of questions (6.5 s; with 8 it was 12.9 s).
- The 3 s wait halved the refusals in short bursts (6 to 3, and 8 to 4). Half was the least it had to do to stay, so it passed with no margin, on small counts. Under steady overload it does not reduce refusals; they only come 3 s later.

The answer would change if a larger burst test shows that the wait saves less than half of the refusals (then refuse at once), or if something other than this API starts calling the model server (then a gateway).

## Consequences

- The idle timeout means a stalled model again, not a queue.
- A place is taken before the database and search work, so a refused question costs almost nothing. The price: a place is also held during the search.
- Each place is a lease that its API copy keeps renewing. If a copy crashes, its places come back when the leases run out.
- While Redis does not answer, each copy counts alone, as the rate limit does; the total can then exceed the limit.
- Waiting questions are not served in order of arrival. The wait is short, so nobody waits long, but a newcomer can be served first.
- The right limit depends on the model server, and the app cannot read it from there. 4 is right for Ollama as measured, which works on one answer at a time. A server that works on many at once needs a higher number, found with the same test; left at 4, it would refuse questions it could answer. Ollama on a processor needs a lower one: there two at once failed 10 times out of 11 in a quick check, so `compose.ollama.yaml` sets 1.

## Change log

- 2026-12-24: drafted before the code and the load test.
- 2026-12-24: accepted after the load test; measured numbers added, the default limit set to 4 (#408).
