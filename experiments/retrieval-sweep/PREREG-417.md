# Tuning the retrieval settings as a set: rules fixed before the run (#417)

Plan: Claude Opus 5.6 (chat b5c574), 2026-12-25, not checked. Written before any result of this sweep was seen. Already known and not blind: #416 compared 5 chunks with about 11 on all 208 questions ([far-context.md](../../docs/benchmarks/far-context.md)).

## Question

Do other values of these settings find the right passages more often than today's, and what do they cost in time and prompt size? Baseline, read in the code at `0856700`: 30 candidates per search, RRF `k` 60, `rerank_depth` 20, `top_k` 6, chunks of 1,200 characters with 150 overlap, abstain cut-off 0.6929 with the reranker.

## Data and split

- 208 blind questions (one passage each): the deciding set. 40 multi-chunk questions (#183): **exploratory**, no human check yet, never decide anything.
- **Split:** halves A and B of 104 questions, drawn once with seed 417 by source passage.
- **Two-way check:** choose on A and report on B, then choose on B and report on A. The pooled held-out figure covers all 208 questions. If the halves choose different values, say so and keep today's value.
- **Is 208 enough?** One half gives about +-6 points at a 90% hit rate, all 208 about +-4 (normal formula). Paired differences are narrower, but a gain of 1 or 2 points will probably stay undecided. "No difference shown" is then the result, not "equal".
- One book only: intervals do not cover other books.

## Runs

| Stage | Values | Where |
|---|---|---|
| 1. Reranker off | candidates 10, 20, 30, 50; RRF `k` 10, 30, 60, 100; `top_k` 3, 5, 6, 8, 11, 15, 20 | Laptop, minutes: save both searches 60 deep once through the app's searcher, then compute every combination |
| 2. Reranker on | depth 5, 10, 20, 30, 40, 60, with the same `top_k` values | Kaggle processors: only pairs not already scored for #416 |
| 3. Chunk size and overlap | 600/75, 900/110, 1,200/0, 1,200/150, 1,800/225, 2,400/300, and 1,200/150 that always repeats the last sentence when it fits | Embedding and search on the laptop with the reranker off; then today's size and the best two with the reranker, on Kaggle |
| 4. Response time | today's values and each value proposed for a change | Laptop, in the mode named in the result; not Kaggle |

The value lists are our own choice: a coarse grid around today's values.

- **Reranker check first:** Kaggle runs other software than the app's reranker server. Score 200 pairs that #416 already scored. Use Kaggle only if at least 99% of scores differ by less than 0.01 and the order per question stays the same except between such near-equal scores. Otherwise score on the laptop.
- **Chunk sizes are compared at equal prompt length** (the characters of today's 6 chunks), because more text always holds more passages. The app's current chunker is used, not the frozen copy. Gold follows the evidence sentence: a chunk counts when it holds the whole sentence; if no chunk does, the question is a miss.
- **Known bias:** the questions were drawn from 1,200-character chunks, which favours that size. No question needs two neighbouring sentences, so a gain from overlap cannot show here.
- **Setup check:** today's values at 5 chunks give 90.4% without the reranker and 95.7% with it (#416), within 1 point, or the run is invalid until explained.

## Decision rules

1. **Candidates, RRF `k`, depth, chunk size:** change only if the pooled held-out gain in hit rate at `top_k` 6 has a 95% interval (paired bootstrap, 10,000 resamples) above 0. A smaller depth or fewer candidates may also be adopted to save time if the interval's lower end is above -1 point.
2. **`top_k`:** more chunks can never lower the hit rate, so a gain alone is no reason. Report hit rate, tokens and price per question for every value. Recommend the smallest value whose hit rate on the choosing half is within 1 point of the rate at 20. The default changes only if the prompt fits the context window and the first-token time stays inside the limit of [load-test.md](../../docs/benchmarks/load-test.md) (95% of answers start within 1.0 s). The page states that the effect on the answers is not measured, and that #416 had already shown the direction.
3. **Abstain cut-offs** are re-checked after any adopted change that touches them, by the method of [abstain.md](../../docs/benchmarks/abstain.md).
4. HNSW values belong to #521; BM25 `k1` and `b` are not swept, and the page says so.

The 1-point margins and the 99% and 0.01 limits are the author's judgement, with no source.
