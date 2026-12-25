# 0016: The app caches nothing yet; a measured repeat rate reopens the question

**Status:** Accepted   **Date:** 2026-12-25
**Decided by:** agents (no stored answers: owner)   **Confidence:** medium

## Context

The app computes every question from the start, also one that the same user asked a minute ago. A cache could keep question vectors, search results or whole answers. It pays only when questions repeat, and there is no real traffic, so nobody knows how often they do.

A cache can also be wrong: it can return an answer from an older version of a book, another user's answer, or the answer to a slightly different question.

On 2026-12-24 the owner decided to use the model server's own prompt memory and to drop storing finished answers ([#493](https://github.com/phuchaitt3/book-rag-app/issues/493)). This record adds the measurement for every kind of cache.

The limits were set before the runs. A cache pays when it cuts the mean time to the first token by at least 5% and 100 ms, and it is built now only if it pays at 10% repeated questions or fewer. All three numbers are our own judgement.

## Options considered

Measured on 2026-12-24 with 208 questions on one PC, without the reranker, which is the default ([results](../benchmarks/cache.md)).

- **No cache.** Nothing to go stale and nothing to run. Every repeat costs the full time.
- **Question vectors.** The safest, and what two of five open-source apps we read do. Saves 53 ms of 812 ms, so it never pays here.
- **Search results.** Also help after earlier turns. Save 77 ms, so they never pay without the reranker.
- **Whole answers, same wording.** Save almost everything, and free a place for another question. Pay from 12.5% repeats, or from 65% when the model server still remembers the prompt. Cannot serve a question with earlier turns.
- **Whole answers, similar wording.** Would be found more often. But even at a similarity of 0.99, 1 of 105 questions with one changed detail got a wrong match, and only 3 of 208 rewordings were recognised.

For the place, process memory, Postgres and Redis were all fast enough (p95 of a read at most 3 ms).

## Decision

The app caches nothing for now. We count how often questions repeat ([#531](https://github.com/phuchaitt3/book-rag-app/issues/531)), and look at this again when one of these happens:

- The repeat rate reaches 12.5%. The candidate is then whole answers for the same wording, and the owner is asked first. If the model server is given enough memory to remember most repeated prompts, the rate is 65% instead.
- The reranker is switched on by default. Search results would then pay from about 6% (an estimate, not measured).

## Why

Nine tenths of the wait is the model reading the prompt. Only a stored answer skips that, and it needs more repeats than the limit allows. The model server's prompt memory gives much of the same gain, 78 ms instead of 730 ms for a repeat it still holds, and it cannot return a wrong or old answer because the model still writes each one.

The whole-answer result is close: it depends on the 100 ms limit. With the 5% limit alone it would pay from 5.1%. We still wait, because no repeat has been counted and a stored answer carries the largest risk.

## Which figures move with the setup

- **Only for this setup:** every time, and so every break-even rate (12.5%, 65%, 5.1%, 6%). They come from Ollama and Redis in containers on one PC with the 0.5B model. The 2.7 s for the reranker comes from the local reranker on a laptop.
- **With a vendor's answer model** ([ADR 0013](0013-hosted-answer-model-first.md)) the rates have to be calculated again before they are compared with a counted one. The first token takes another time, and a stored answer also saves the price of the question, which these limits do not count.
- **Anywhere:** the safety rules below, and that a cache cannot save more than the share of questions that repeat.

## Consequences

- Repeated questions keep costing full model time. At 10% repeats that is about 0.15 s of model time per request that a cache would save.
- Nothing has to be cleared when a book is changed or deleted.
- The safety rules are written as code with one test each, outside the app (`experiments/cache/cachelib.py`): the owner, the books' latest ingestion jobs and all settings are in the key; answers with earlier turns and failed or cut-off answers are never stored; a store that is down or slower than 50 ms counts as a miss; nothing lives longer than 24 hours.
- A later build starts from those rules and adds what common practice asks for: identical questions at the same moment cause one computation; hits, misses and errors are counted; the size is limited; the stored format has a version; and the load is tested with the cache off. Deleting a book must also remove its stored text at once.
- If one is built, Redis is the likely place: all API copies share it and the app already uses it. It would come after the upload queue moves there ([#502](https://github.com/phuchaitt3/book-rag-app/issues/502)).
- Similar wording is not offered. A cut-off plus a yes-or-no check by a model is untested here.

## Change log

- 2026-12-25: accepted with the measurement (#513).
