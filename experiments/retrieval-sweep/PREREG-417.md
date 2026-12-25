# Tuning the retrieval settings as a set: rules fixed before the run (#417)

Plan: Claude Opus 5.6 (chat b5c574), 2026-12-25; checked the same day by Claude Opus 5.6 in a new session, which changed the points listed at the end. Written and changed before any result of this sweep was seen. Already known and not blind: #416 compared 5 chunks with about 11 on all 208 questions ([far-context.md](../../docs/benchmarks/far-context.md)).

## Question

Do other values of these settings find the right passages more often than today's, and what do they cost in time and prompt size? Baseline, read in the code at `0856700`: 30 candidates per search, RRF `k` 60, `rerank_depth` 20, `top_k` 6, chunks of 1,200 characters with 150 overlap, abstain cut-off 0.6929 with the reranker.

## Data and split

- 208 blind questions (one passage each): the deciding set. 40 multi-chunk questions (#183): **exploratory**, no human check yet, never decide anything.
- **Split:** halves A and B of 104 questions, drawn once with seed 417 by source passage.
- **Two-way check:** choose on A and report on B, then choose on B and report on A. The pooled held-out figure covers all 208 questions and judges the choosing itself. If it passes, the adopted value is the one chosen on all 208, and it must not lose to today's in either half. If the halves choose different values, the page says so.
- **Choosing:** the highest hit rate at `top_k` 6 over the full grid (candidates x `k`; with the reranker also x depth). Ties go to the fewest settings changed from today, then the smaller depth, then fewer candidates, then the `k` nearest to 60 (as a ratio; added with the code, before the first run). Among chunk sizes, ties go to the fewest parts changed (size, overlap, last sentence), then the size nearest to 1,200 (as a ratio), then the smaller overlap (added before stage 3 was scored).
- **Is 208 enough?** One half gives about +-6 points at a 90% hit rate, all 208 about +-4 (normal formula). Paired differences are narrower, but a gain of 1 or 2 points will probably stay undecided. "No difference shown" is then the result, not "equal".
- One book only: intervals do not cover other books.

## Runs

| Stage | Values | Where |
|---|---|---|
| 1. Reranker off | candidates 10, 20, 30, 50; RRF `k` 10, 30, 60, 100; `top_k` 3, 5, 6, 8, 11, 15, 20 | Laptop, minutes: save both searches 60 deep once through the app's searcher, then compute every combination |
| 2. Reranker on | depth 5, 10, 20, 30, 40, 60, with the same `top_k` values | Kaggle processors: only pairs not already scored for #416 |
| 3. Chunk size and overlap | 600/75, 900/110, 1,200/0, 1,200/150, 1,800/225, 2,400/300, and 1,200/150 that always repeats the last sentence when it fits | Embedding and search on the laptop with the reranker off; then today's size and each half's best two others with the reranker, on Kaggle |
| 4. Response time | reranker time for every depth; search time for every number of candidates; first token of the shipped answer model for every `top_k` | Laptop, in the mode named in the result; not Kaggle. 20 questions (seed 417) one at a time after 3 warm-ups, values in rotating order; median and range |

The value lists are our own choice: a coarse grid around today's values.

- **Reranker check first:** Kaggle runs other software than the app's reranker server. Score 200 pairs that #416 already scored. Use Kaggle only if at least 99% of scores differ by less than 0.01 and the order per question stays the same except between such near-equal scores. Otherwise score on the laptop.
- **If stage 2 is too slow** (judged by the trial's speed only): all depths, but candidates 30 and 50 and `k` 60 only.
- **Stage 1 check:** the app's own retriever, run at 10 and 30 candidates, must give the same order as the computed one for every question.
- **Chunk sizes are compared at equal prompt length** (per question, the characters of today's 6 chunks), because more text always holds more passages. Each size passes the number of chunks whose length is nearest to that, at least one; stopping below it would cost large chunks half a chunk on average. With the reranker, each size reranks about the same amount of text: depth 20 x 1,200 / size. The app's current chunker is used, not the frozen copy. Gold follows the evidence sentence: a chunk counts when it holds the whole sentence; if no chunk does, the question is a miss, and the page gives the number of such questions per size.
- **Known bias:** the questions were drawn from 1,200-character chunks, which favours that size. No question needs two neighbouring sentences, so a gain from overlap cannot show here.
- **Setup check:** today's values at 5 chunks give 90.4% without the reranker and 95.7% with it (#416), within 1 point, or the run is invalid until explained.

## Decision rules

1. **Candidates, RRF `k`, depth, chunk size:** change only if the pooled held-out gain in hit rate at `top_k` 6 has a 95% interval (paired bootstrap, 10,000 resamples) above 0. Candidates, `k` and chunk size serve both modes: a gain in one mode counts only if the other mode's interval is not wholly below 0.
2. **A cheaper value** (depth 5 or 10; candidates 10 or 20; the rest as today) may be adopted if at most 1 of the 208 questions loses its passage and the measured time falls. With 1 lost question, up to 2.3% could be losing in truth (exact one-sided 95% bound); accepting that is our own judgement.
3. **`top_k`: the default stays 6 in this issue, whatever the sweep shows.** More chunks can never lower the hit rate, they raise the price and the first-token time, and their effect on the answers is not measured (#287 is parked), so a hit rate cannot justify a change. The page gives hit rate, tokens, price and first-token time for every value, and names the smallest value within 1 point of the rate at 20 (each half, and all 208) as the one to test on answers. #525 uses 6 and that value.
4. **Abstain cut-offs** are re-checked after any adopted change that touches them, by the method of [abstain.md](../../docs/benchmarks/abstain.md).
5. HNSW values belong to #521; BM25 `k1` and `b` are not swept, and the page says so.

The 1-point margins, the 1 lost question, and the 99% and 0.01 limits are the author's judgement, with no source.

Secondary, never decides: MRR@10, which can show a change of order that the hit rate misses.

## Changed by the check, before the first run

- **`top_k` rule:** the first version could change the default if 95% of answers started within 1.0 s, a limit taken from load-test.md. That limit is for a load test with a fake answer model and measures the start of the response, not the first word, so it cannot judge this.
- **Halves that disagree** no longer block a change by themselves: with 16 or 96 combinations they would nearly always differ, and no result could have changed anything.
- **Cheaper values:** the first version asked for a bootstrap interval above -1 point. If no question changes, that interval is 0 to 0 and passes, although 208 questions cannot rule out a loss of 1.4 points.
- **Added:** ties, nearest-length rule, equal reranked text per size, time for every value (the issue asks for it), the check against the app's retriever.

## Changed after stage 1, before any new reranker score

Known when this was written: stage 1, stage 3 with the reranker off, and what #416's scores already give (today's setting with the reranker finds 201 of 208 at `top_k` 6). The user asked whether all of the scoring is needed. The full grid and three chunk sizes would need 28,672 new pairs, about 1 h 45 min in ten Kaggle runs.

- **Only the 7 missed questions can be won**, and under rule 1 a gain needs at least 4 won questions with none lost (3 won gives an interval that starts at 0). So the missed questions are scored first, for every combination of stage 2 and for the three chunk sizes: at most 257 + 542 pairs.
- **Stop rule:** for stage 2 and for the chunk sizes separately, take in each half the most missed questions that any one option wins, and add the two halves. This is the most that the held-out gain can be, because it counts no lost question. Below 4, no option can be adopted and the rest is not scored. At 4 or more, the rest of that part is scored as planned, after the user agrees to the time.
- **Cheaper values** (rule 2) are scored for all 208 questions: depth 5 and 10 need nothing new, 10 and 20 candidates need at most 91 + 269 pairs.
- **What the page loses:** for depths 30, 40 and 60, and for the other chunk sizes with the reranker, it gives the most they could win instead of a measured rate, and no reranker figure for the 40 multi-chunk questions beyond today's setting.
- **Kaggle check passed:** all 200 scores within 0.005 of the app's server, no pair in another order, 2.74 s a pair ([kaggle-trial.json](results/kaggle-trial.json)).
- **Response times** are measured in night mode (the user's choice, 2026-12-25).

## Changed after the missed questions were scored

Known when this was written: which of the 7 missed questions each option wins. In the most favourable halves that is 3 + 1 = 4 for candidates, `k` and depth, and 3 + 2 = 5 for the chunk sizes, so the stop rule above asked for the rest: about 7,150 more pairs for stage 2 and about 16,000 for the chunk sizes, on the 208 questions alone.

- **Sure losses are now counted too.** The rule above counted wins only. Some losses are certain without a new score: every pair of a question already has one, or its right passage is not among the chunks that are reranked. Every option is taken as the one reported on A, and every option as the one reported on B, with its wins and only these sure losses. If even the best such pair has an interval that does not start above 0, rule 1 cannot be met whatever the other scores are, and they are not made.
- **Rule 1 is unchanged.** Full scoring could only add losses, because every win is already counted. So this gives the decision that full scoring would give, not an estimate of it.
- **Result:** both parts stop. Best case: 1 won and none lost for candidates, `k` and depth, 2 won and none lost for the chunk sizes ([scores-reranker-on.json](results/scores-reranker-on.json)).
- **Response times:** a round is repeated when programs outside Docker and the timing script use over 10% of the processors. The first version timed a fixed piece of work instead, but in a trial that also slowed while the answer model ran, so it could not tell the two apart. Changed before the first real timing run; the 10% is our own choice.
