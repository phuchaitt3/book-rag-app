# Chunks that depend on text elsewhere: section titles and neighbouring chunks

Issue #416, 2026-12-24. The rules were fixed before any result: [PREREG-416.md](../../experiments/far-context/PREREG-416.md).

**Result: neither change is adopted. The app keeps its pipeline.**

| Option | Adopt? | Why |
|---|---|---|
| Section title in the indexed text | **No** | Hit@5 rises by 1.0 to 1.4 points without the reranker, and chance alone can explain that (n=208 questions, both intervals include 0) |
| Chunks before and after each hit | **No** | At the same prompt length, simply passing more of the ranked chunks finds as much or more; in today's prompt length, neighbours lose 12 points |

## What was compared

One book (*Việt Nam sử lược*, Quyển I, proofread HTML text, 359 chunks) and two question sets:

- **208 blind questions**, each answered by one passage. Hit@5: is that passage among the chunks passed on?
- **40 questions that need several chunks** (#183). Recall@5: the share of the needed passages passed on. **Exploratory**: the owner has not checked these questions yet.

| Arm | What it does |
|---|---|
| B | today's pipeline, 5 chunks |
| T1 | section title in front of the chunk for the embedding only |
| T2 | section title in the text everywhere: embedding, keyword search, reranker |
| N | B's 5 hits plus the chunk before and after each, in the same section |
| N-same | hits with their neighbours, cut to the length of B |
| B-long | B's ranking, as many chunks as fit in the length of N |

A longer prompt holds more passages whatever is in it. So the fair tests are **N against B-long** and **N-same against B**, which compare equal lengths. Every arm ran through the app's own search code, with the reranker off (the default) and on.

**Setup check:** B without the reranker gives 90.4%, the figure [published before](e2e-real-model.md) for this text.

## Figures

Percent, with 95% intervals. Prompt size is for the 208 questions: the median number of tokens of the whole answer prompt, counted with the shipped answer model's tokenizer.

| Arm | Hit@5, reranker off (n=208) | Hit@5, reranker on (n=208) | Recall@5, off (n=40, exploratory) | Recall@5, on (n=40, exploratory) | Prompt tokens, off |
|---|---|---|---|---|---|
| B | 90.4 [86.5, 94.2] | 95.7 [92.8, 98.1] | 74.2 [64.2, 83.8] | 92.5 [86.2, 97.5] | 2,325 |
| T1 | 91.8 [88.0, 95.2] | 96.2 [93.3, 98.6] | 77.5 [68.8, 86.2] | 92.5 [86.2, 97.5] | 2,333 |
| T2 | 91.3 [87.5, 94.7] | 96.6 [94.2, 99.0] | 78.8 [68.8, 87.5] | 91.2 [85.0, 96.2] | 2,335 |
| N | 92.8 [88.9, 96.2] | 97.6 [95.2, 99.5] | 80.4 [71.2, 88.8] | 95.0 [90.0, 98.8] | 5,010 |
| B-long | 95.2 [92.3, 98.1] | 97.6 [95.2, 99.5] | 87.5 [80.0, 93.8] | 93.8 [88.8, 98.8] | 4,833 |
| N-same | 78.4 [72.6, 83.7] | 89.9 [85.6, 93.8] | 45.8 [37.1, 54.6] | 55.8 [49.6, 62.5] | 1,607 |

Differences in points, question by question (paired bootstrap, 10,000 resamples):

| Comparison | n=208, off | n=208, on | n=40, off (exploratory) | n=40, on (exploratory) |
|---|---|---|---|---|
| T1 - B | +1.4 [-1.0, 3.8] | +0.5 [0.0, 1.4] | +3.3 [-5.4, 12.1] | 0.0 [-3.8, 3.8] |
| T2 - B | +1.0 [-1.4, 3.4] | +1.0 [-1.4, 3.4] | +4.6 [-2.9, 12.1] | -1.2 [-6.2, 2.5] |
| **N - B-long** (same length) | -2.4 [-5.3, 0.5] | 0.0 [-2.4, 2.4] | -7.1 [-15.8, 1.7] | +1.2 [0.0, 3.8] |
| **N-same - B** (same length) | -12.0 [-17.3, -7.2] | -5.8 [-9.1, -2.4] | -28.3 [-37.9, -18.3] | -36.7 [-43.3, -29.2] |
| N - B (longer prompt) | +2.4 [0.5, 4.8] | +1.9 [0.5, 3.8] | +6.2 [1.2, 11.2] | +2.5 [0.0, 6.2] |

- **First place:** the right passage comes first for 66.3% (B), 66.8% (T1) and 66.8% (T2) of the 208 questions without the reranker, so titles do not improve the order either.
- **Room in the prompt:** the app passes 6 chunks. With neighbours of all 6, the longest prompt has 8,129 tokens of the model's 8,192, and 1.9% of the 208 prompts leave fewer than 512 tokens for the answer (reranker off). Today's longest is 2,997.

## Why the gain is small

Counted on the 208 questions: in 82 of them (39%), a name in the question is missing from the passage that answers it. For the name that is farthest away:

| Where it is | Questions |
|---|---|
| in the section title | 1 |
| in a neighbouring chunk | 8 |
| only elsewhere in the book | 45 |
| nowhere in the book as spelled in the question | 28 |

So the dependence is real, and these questions are found less often (84.1% [75.6, 91.5], n=82, against 94.4% [90.5, 98.4], n=126, reranker off). But the two changes reach the missing name in only 9 of the 82. The book also has only 28 different section titles for 359 chunks, so a title is the same for about 13 chunks and hardly tells them apart. That last reason is an inference; it was not tested separately.

## What follows

- **More ranked chunks** look better than neighbours: B-long beats B by 4.8 points [1.9, 7.7] (n=208, reranker off), for about twice the prompt. It cannot lose this comparison, since it contains B's chunks, and it was not a planned test. Whether the answer model gains from a longer prompt is not measured. The number of chunks passed is chosen in #417.
- **Not tried here:** a model-written note in front of each chunk (contextual retrieval), summaries of groups of chunks (RAPTOR) and searching in several steps. These can reach text elsewhere in the book, where 45 of the 82 names are. Each costs model calls, while indexing or for every question.
- **What would change the decision:** a book whose section titles are many and specific (a law or a manual), or a larger question set. With 208 questions and a start near 90%, only gains of about 3 points or more can be told from chance.

## Limits

- One Vietnamese history book. Its questions were written from single passages, so most can be answered without far text.
- The figures say whether the right passage reaches the answer model, not whether the answer is right.
- A shared name is a rough sign of dependence: it misses pronouns ("that treaty") and counts other spellings of a name as missing.

## Run

- Commit `75bab1c` (scripts and rules), main at `be4c9f5`. Raw rankings and scores: [results](../../experiments/far-context/results/).
- Laptop for all arms: Intel Core i7-9750H, 16 GB memory, NVIDIA GTX 1660 Ti 6 GB, driver 616.92, GPU clock at most 1,500 MHz until 19:56 and at most 1,350 MHz after. No time is reported, and the figures do not depend on speed.
- bge-m3 embeddings from Ollama, bge-reranker-v2-m3 from the app's reranker image, PostgreSQL from the app's own schema.
- To repeat: `experiments/far-context/run_416.sh`.
