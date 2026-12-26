# Search and rerank settings, tuned as a set

Issue #417, 2026-12-25. The rules were fixed before the runs, and each later change is dated and explained: [PREREG-417.md](../../experiments/retrieval-sweep/PREREG-417.md).

**Result: every setting keeps its value.** No other value finds the right passage more often by more than chance can explain. Passing more chunks to the answer model does find more, but it costs money and time on every question, and its effect on the answers is not measured.

| Setting | Value | Decision | Why |
|---|---|---|---|
| Candidates per search | 30 | **keep** | 20 would save 8 ms of about 1.9 s before the first word (4.8 s with the reranker), and loses 1 question with the reranker. 10 loses 5 without it, though it wins 7. 50 wins 1 and loses 1 without it |
| RRF `k` | 60 | **keep** | With 30 candidates, 10, 30 and 100 change at most 7 of 208 questions, in both directions |
| `RERANK_DEPTH` | 20 | **keep** | 10 loses 5 of 208 questions and 5 loses 9; more than 20 can win at most 1 |
| `top_k` (chunks passed) | 6 | **keep**; test 15 (reranker off) and 8 (on) on answers | More chunks cannot lower the hit rate, so a hit rate cannot justify the price. The rule was fixed before the run |
| Chunk size / overlap | 1,200 / 150 characters | **keep** | At equal prompt length no size is better; 2,400 is worse by 7.7 points |
| Always repeat the last sentence (#414) | no | **keep** | -1.4 points [-4.8, 1.9] on the 208 questions |
| Abstain cut-offs | 0.6929 reranked, 0.0299 fused | **unchanged** | Nothing they depend on changed, so no new check was needed |
| HNSW values | 16 / 64 / 40 | not tested here | [#521](index-settings.md) |
| BM25 `k1` and `b` | 1.2 / 0.75 | **not swept** | They stay at the usual defaults; no claim that they are best for this book |

No new setting is offered to users. That stays the owner's choice.

## What was compared

One book (*Việt Nam sử lược*, Quyển I, proofread text) and two question sets:

- **208 blind questions**, each answered by one passage. They decide. Hit rate: is that passage among the chunks passed on?
- **40 questions that need several chunks** (#183). Recall: the share of the needed passages passed on. **Exploratory**: no human has checked them yet, so they decide nothing.

**Choosing and reporting are kept apart.** The 208 questions were split once into halves of 104. The best value on one half is reported on the other, and the reverse. The two reports together are the "held-out" figure. Without this, the best of many values always looks better than it is.

**Setup check:** today's settings at 5 chunks give 90.4% without the reranker and 95.7% with it, the figures [published before](far-context.md).

Intervals are 95%, from a paired bootstrap with 10,000 resamples.

## Candidates, RRF `k` and rerank depth

**Without the reranker (the default)**, hit rate at 6 chunks, percent. Today: 92.8 [88.9, 96.2].

| Candidates | `k` 10 | `k` 30 | `k` 60 | `k` 100 |
|---|---|---|---|---|
| 10 | 93.8 | 93.8 | 93.8 | 93.8 |
| 20 | 94.7 | 94.2 | 94.7 | 94.7 |
| **30** | 94.2 | 92.3 | **92.8** | 92.8 |
| 50 | 94.7 | 93.3 | 92.8 | 92.8 |

20 candidates at `k` 60 look better here: 4 questions won, none lost, +1.9 points [0.5, 3.8]. That interval ignores that it is the best of 16 combinations. **Reported on questions it was not chosen on, the gain is gone: -0.5 points [-3.8, 2.9]**, 6 won and 7 lost. The two halves also choose different values (10 candidates with `k` 60, and 20 with `k` 10).

**With the reranker**, today's settings find 96.6% [94.2, 99.0], so only 7 of 208 questions are left to win. The cheaper values, scored on all 208:

| Change from today | Hit rate at 6 chunks | Questions lost | Questions won |
|---|---|---|---|
| 20 candidates | 96.2 [93.3, 98.6] | 1 | 0 |
| 10 candidates | 96.6 [94.2, 99.0] | 0 | 0 |
| depth 10 | 94.2 [90.9, 97.1] | 5 | 0 |
| depth 5 | 92.8 [88.9, 96.2] | 9 | 1 |

**The other combinations were not scored in full.** A clear gain needs at least 4 won questions and none lost. The 7 missed questions were scored for all 96 combinations. Counting every win, and only the losses that are already certain, the best case is 1 won. More scoring could only add losses, so it could not change the decision. The page therefore has no measured hit rate for depths 30, 40 and 60.

## Chunk size and overlap

Each size passes about as much text as today's 6 chunks, because more text always holds more passages. Reranker off.

| Size / overlap | Chunks in the book | Passed (mean) | Hit rate, n=208 | Difference from today | Recall, n=40 (exploratory) |
|---|---|---|---|---|---|
| 600 / 75 | 730 | 12.6 | 93.3 | +0.5 [-3.4, 3.8] | 80.0 |
| 900 / 110 | 477 | 8.1 | 93.8 | +1.0 [-1.9, 3.8] | 78.8 |
| 1,200 / 0 | 339 | 6.0 | 89.4 | -3.4 [-7.2, 0.0] | 77.5 |
| **1,200 / 150** | 358 | 6.0 | **92.8** | | 77.5 |
| 1,200 / 150, always repeat the last sentence | 373 | 6.0 | 91.3 | -1.4 [-4.8, 1.9] | 85.0 |
| 1,800 / 225 | 240 | 4.0 | 89.4 | -3.4 [-7.7, 1.0] | 69.2 |
| 2,400 / 300 | 185 | 3.0 | 85.1 | -7.7 [-12.5, -3.4] | 75.4 |

- **Held out:** the size chosen on one half and reported on the other gives -1.4 points [-5.3, 1.9].
- **With the reranker:** the sizes 600, 900 and "always repeat" were scored on the 7 missed questions. The best case, counted as above, is 2 won. 4 are needed.
- **A sentence cut in two:** at size 600, no chunk holds the whole evidence sentence for 2 of the 208 questions; both count as misses. At the other sizes this never happens.
- **Known bias:** the questions were written from 1,200-character chunks, which favours that size. No question of the 208 needs two neighbouring sentences, so a gain from overlap cannot show there. The 40 multi-chunk questions hint at one for "always repeat" (85.0 against 77.5). They are too few and unchecked, so this is a reason to test it, not a result.

## How many chunks to pass

Hit rate and recall in percent. Prompt tokens are the mean of the 208 prompts, counted with the shipped answer model's tokenizer. The price is per 1,000 questions, with 45 answer tokens each, at 0.10 / 0.50 USD per million input / output tokens (Claude Haiku 5.5, gpt-6-luna) and at 0.30 / 2.50 (Gemini 3.5 Flash-Lite). Prices were read on 2026-12-24 ([source](llm-hosting-cost.md)). The intervals of the exploratory column are 10 to 20 points wide ([off](../../experiments/retrieval-sweep/results/scores-reranker-off.json), [on](../../experiments/retrieval-sweep/results/scores-reranker-on.json)).

| Chunks | Hit rate, off | Hit rate, on | Recall n=40, off / on (exploratory) | Prompt tokens, off | USD per 1,000, Haiku / Gemini | First word, median (range) |
|---|---|---|---|---|---|---|
| 3 | 86.1 [81.2, 90.9] | 95.2 [92.3, 97.6] | 62.9 / 81.7 | 1,493 | 0.17 / 0.56 | 1.0 s (0.8 to 1.1) |
| 5 | 90.4 [86.1, 94.2] | 95.7 [92.8, 98.1] | 74.2 / 92.5 | 2,325 | 0.26 / 0.81 | 1.5 s (1.3 to 1.6) |
| **6** | **92.8** [88.9, 96.2] | **96.6** [94.2, 99.0] | 77.5 / 92.5 | 2,739 | 0.30 / 0.93 | 1.9 s (1.5 to 2.0) |
| 8 | 95.2 [92.3, 98.1] | 97.1 [94.7, 99.0] | 85.0 / 93.8 | 3,574 | 0.38 / 1.18 | 2.5 s (2.2 to 2.8) |
| 11 | 96.2 [93.3, 98.6] | 97.6 [95.2, 99.5] | 87.5 / 93.8 | 4,833 | 0.51 / 1.56 | 3.9 s (3.3 to 4.2) |
| 15 | 98.1 [96.2, 99.5] | 98.1 [96.2, 99.5] | 91.2 / 93.8 | 6,500 | 0.67 / 2.06 | 5.8 s (4.9 to 6.3) |
| 20 | 98.1 [96.2, 99.5] | 98.1 [96.2, 99.5] | 93.8 / 93.8 | 8,584 | 0.88 / 2.69 | not comparable: prompts cut (below) |

- **Tokens with the reranker on** differ by at most 12 per prompt on average, so the prices differ by at most one cent per 1,000 questions. A vendor counts Vietnamese text differently; that was not measured.
- **Value to test on answers:** the smallest one within 1 point of the rate at 20 chunks is **15 without the reranker** (the halves give 15 and 8) and **8 with it** (11 and 3). The halves disagree, so these are candidates for a test, not findings. #525 uses 6 and these.
- **The reranker finds the same with fewer chunks:** 3 chunks with it find as much as 8 without (95.2%). It adds its own time to every question (next section).
- **At 20 chunks the prompt does not fit.** The local server is set to 8,192 tokens. In the timing run it read only 4,098 tokens for 15 of 20 questions: it cuts a prompt that is too long to about half and reports no error. Those came back in 3.4 s, faster than 11 chunks, because half of the text was gone. The 5 that fitted took 7.1 to 8.5 s, and the longest left 4 tokens of room for the answer. So the hit rate at 20 is not what the model sees. The API accepts 20; the web page always uses 6. The fix has its own issue (#541).
- **At 15 chunks it fits, with little to spare:** the longest prompt has 7,041 tokens, which leaves 1,151 for the answer (at most 512) and for the earlier conversation.

## Response times

Laptop in night mode (hardware below), 20 of the 208 questions one at a time, each value once per question. Median and range.

| Candidates per search | Both searches in Postgres |
|---|---|
| 10 | 61 ms (56 to 70) |
| 20 | 65 ms (62 to 75) |
| **30** | 73 ms (67 to 83) |
| 50 | 80 ms (76 to 86) |

| `RERANK_DEPTH` | Reranker |
|---|---|
| 5 | 0.7 s (0.6 to 0.8) |
| 10 | 1.4 s (1.2 to 1.6) |
| **20** | 2.8 s (2.5 to 3.1) |
| 30 | 4.3 s (3.9 to 4.8) |
| 40 | 5.7 s (5.2 to 6.3) |
| 60 | 8.7 s (8.1 to 9.5) |

The time to the first word for each number of chunks is in the table above.

- **The reranker and the answer model take nearly all the time**, and each grows in step with the text it reads. The searches take under 0.1 s. This holds for one book of 359 chunks; a large library is another case ([pgvector-scale.md](pgvector-scale.md)).
- **Why not 20 candidates:** the rules allow this cheaper value (at most 1 lost question, and less time) but do not demand it. Losing 1 of 208 means that up to 2.3% could be losing in truth (one-sided 95% bound). Eight milliseconds are not worth that, nor a new check of the abstain cut-offs. This is a judgement. It would change if the searches, not the models, became the slow part.
- **Why not depth 10:** it would save 1.4 s, but it loses 5 questions and the rules allow 1. Whether the reranker is worth its time at all is #438.

## Limits

- One Vietnamese history book and questions written by a model from single passages. With 208 questions and a start near 93%, only gains of about 3 points or more can be told from chance.
- The figures say whether the right passage reaches the answer model, not whether the answer is right. The quality of the shipped 0.5B model is not measured (#287).
- The times come from one laptop in a slowed-down mode, with one question at a time. They show how the cost grows from value to value, not what a server would take.

## Run

- Scripts, rules and every score: [retrieval-sweep](../../experiments/retrieval-sweep/), commit `ee72535`. The app's settings are those of main at `0856700`.
- **Search and embedding:** laptop, through the app's own search code, with bge-m3 embeddings from Ollama. These figures do not depend on speed.
- **Reranker scores:** 1,060 new pairs in five Kaggle processor runs, 1.78 to 2.05 s a pair (a planning figure: the processor of these five was not saved). First, one Kaggle run (Intel Xeon 2.20 GHz, 4 processors, 31 GB) scored 200 pairs that the app's own reranker server had scored: every score within 0.005, no pair in another order ([kaggle-trial.json](../../experiments/retrieval-sweep/results/kaggle-trial.json)).
- **Response times:** 2026-12-25, 15:14, laptop on mains power: Intel Core i7-9750H with turbo off (99% cap), 16 GB memory, NVIDIA GTX 1660 Ti 6 GB held at 1,000 to 1,350 MHz, driver 616.92, Lenovo quiet mode, Docker 29.10.1 with 12 processors and 4.1 GB. The app's own clients, bge-reranker-v2-m3 on the graphics card, `qwen2.5:0.5b-instruct` in Ollama with saved prompts turned off. The three parts ran one after another, so none shared the card.
- **Disturbance:** a round of 20 questions was repeated when other programs used over 10% of the processors. That happened to 1 of 17 rounds (reranker, 13.7%). The kept rounds had 4.9 to 9.3%.
- To repeat: `embed_417.sh`, then `sweep.py`, then `timing_417.sh` in that folder. The question text and the embeddings are not in git.
