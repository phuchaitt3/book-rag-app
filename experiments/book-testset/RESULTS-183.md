# Results for the multi-chunk question set (issue #183)

## Rewritten set, 40 questions (2026-12-01): LLM-reviewed only

Every figure in this section is **LLM-reviewed only**: the same model wrote and reviewed the questions, and the owner's check ([review-183.md](review-183.md)) has not been done. Rules: [PREREG-183.md](PREREG-183.md) section 5, fixed before any new question was written (section 5.5 during the review, before any ranking). Questions: [questions.multi.jsonl](questions.multi.jsonl). Rankings: [rankings.multi.json](rankings.multi.json), rescored with no model run. Run from `experiments/book-testset`, after `fetch_book.py` has made `data/chunks.jsonl`: `uv run --frozen --with numpy python multichunk.py score rankings.multi.json`. It also prints the exploratory figures below.

**The set.** 40 questions: 39 need 2 passages, 1 needs 3. 16 compare, 11 bridge, 7 cause and effect, 6 summary. 1.12 gold chunks per required part. No question is inside a chunk, and the kernel found no near-duplicate against the bge-m3 index. Mean word overlap with the gold chunks is 0.695 (exploratory).

**Run.** One private Kaggle kernel, one Tesla T4, fp32, commit c89ca6d; Python 3.13.16, torch 2.11.0+cu130, sentence-transformers 5.7.0, transformers 5.20.2, numpy 2.1.3, scipy 1.16.3; 960 s in total. Model revisions: distiluse-base-multilingual-cased-v1 `826fee3d`, bge-m3 `5617a9f6` (a second snapshot, `9a0624b8`, was also in the cache), bge-reranker-v2-m3 `953dc6f6`.

**Control.** The same run reranked the single-sentence seen and blind sets (208 questions each). All 20 Hit@1 and Hit@5 figures match the published table in [book-retrieval.md](../../docs/benchmarks/book-retrieval.md) to one decimal, so no difference is over 1.0 point.

### Figures (percent, 95% CI, 40 questions, LLM-reviewed only)

| Arm | Design | Recall@5 (headline) | Hit@5 | All@5 | Recall@10 | Hit@1 | Hit@10 |
|---|---|---|---|---|---|---|---|
| 2 | distiluse, chunk index | 3.8 (0.0–8.8) | 7.5 (0.0–17.5) | 0.0 | 3.8 (0.0–8.8) | 2.5 (0.0–7.5) | 7.5 (0.0–17.5) |
| 3 | bge-m3, chunk index | 65.4 (53.8–76.2) | 85.0 (72.5–95.0) | 45.0 (30.0–60.0) | 74.2 (62.1–85.0) | 60.0 (45.0–75.0) | 87.5 (75.0–97.5) |
| — | BM25 alone | 66.2 (55.0–76.2) | 87.5 (77.5–97.5) | 45.0 (30.0–60.0) | 81.2 (72.5–88.8) | 67.5 (52.5–80.0) | 97.5 (92.5–100) |
| 4 | bge-m3 + BM25, RRF k=60 | 74.2 (64.2–82.5) | 95.0 (87.5–100) | 52.5 (37.5–67.5) | 87.5 (80.0–93.8) | 65.0 (50.0–80.0) | 100 |
| 5 | arm 4 + bge-reranker-v2-m3, top 20 | **91.2 (85.0–96.2)** | 100 | 82.5 (70.0–92.5) | 92.5 (86.2–97.5) | 90.0 (80.0–97.5) | 100 |
| — | random ranking (floor) | 0.0 | 0.0 | 0.0 | 1.2 (0.0–3.8) | 0.0 | 2.5 (0.0–7.5) |

An interval of one value (100) means every resample gave it; it does not mean the rate is certain.

### Primary comparisons (paired, LLM-reviewed only)

| Comparison | Recall@5 | Hit@5 | Claimed |
|---|---|---|---|
| Arm 4 − arm 3 | +8.8 (2.5 to 16.2) | +10.0 (2.5 to 20.0) | both |
| Arm 4 − BM25 | +7.9 (−4.6 to 19.6) | +7.5 (−5.0 to 20.0) | neither |
| Arm 5 − arm 4 | +17.1 (10.0 to 26.2) | +5.0 (0.0 to 12.5) | Recall@5 only |

### Order of the arms, beside the single-sentence set

| Set | Order |
|---|---|
| Multi-chunk, by Recall@5 (LLM-reviewed only) | 5 (91.2) > 4 (74.2) > BM25 (66.2) > 3 (65.4) > 2 (3.8) |
| Single-sentence blind, by Hit@5 | 5 (95.2) > 4 (89.4) > BM25 (86.1) > 3 (84.6) > 2 (10.1) |
| Single-sentence seen, by Hit@5 | 5 (99.0) > 4 = BM25 (91.8) > 3 (87.5) > 2 (12.0) |

No pair swaps places. BM25 and arm 3 are 0.8 points apart here (−12.5 to 15.8), so this set does not order them.

### Without the 11 bridge questions (exploratory, 29 questions, LLM-reviewed only)

The owner's decision named comparison, cause and effect, and summary; `bridge` is a fourth type.

| Arm | Recall@5 | Hit@5 |
|---|---|---|
| 2 | 3.4 (0.0–8.6) | 6.9 (0.0–17.2) |
| 3 | 64.4 (51.1–77.6) | 82.8 (69.0–93.1) |
| BM25 alone | 65.5 (51.7–79.3) | 82.8 (69.0–96.6) |
| 4 | 74.7 (63.2–85.1) | 93.1 (82.8–100) |
| 5 | 89.7 (81.0–96.6) | 100 |

| Comparison | Recall@5 | Hit@5 |
|---|---|---|
| Arm 4 − arm 3 | +10.3 (3.4 to 17.2) | +10.3 (0.0 to 20.7) |
| Arm 4 − BM25 | +9.2 (−6.3 to 25.9) | +10.3 (−6.9 to 27.6) |
| Arm 5 − arm 4 | +14.9 (6.3 to 24.7) | +6.9 (0.0 to 17.2) |

The order is the same. What changes: the interval of fusion's Hit@5 gain over bge-m3 now reaches zero.

### By type (exploratory, point estimates, Recall@5, LLM-reviewed only)

| Arm | compare (16) | bridge (11) | cause (7) | summary (6) |
|---|---|---|---|---|
| 3 | 60.4 | 68.2 | 71.4 | 66.7 |
| BM25 alone | 62.5 | 68.2 | 78.6 | 58.3 |
| 4 | 69.8 | 72.7 | 85.7 | 75.0 |
| 5 | 87.5 | 95.5 | 100 | 83.3 |

The groups are too small for any difference between them to be read.

### What it shows (and does not)

- **Hit@5 hides the gap here too.** Arm 4 finds at least one required passage for 95.0% of questions, but all of them in the top 5 for 52.5%.
- **On Recall@5 the reranker adds more than fusion does** (+17.1 over arm 4, against +8.8 for arm 4 over arm 3).
- **Fusion beats bge-m3 alone; it is not shown to beat BM25 alone.**
- **No design decision follows** (pre-registered): the app's retriever stays.
- **Limits.** One book, one writer that is also the reviewer, 40 questions (intervals of ±10 points or wider), no closed-book filter, no owner check yet, no correction for multiple comparisons. The questions were written with the passages in view, which may favour keyword search.

## First set, 30 questions (history)

> **Do not cite the Recall@k, Hit@k or All@k figures below** (owner decision 2026-11-29, [#183](https://github.com/phuchaitt3/book-rag-app/issues/183)). The 30-question set they come from is being replaced: its questions bundle unrelated facts, and at least one is ambiguous and not carried by its own evidence. The text stays as history.

Rules: [PREREG-183.md](PREREG-183.md). Questions: [questions.multi.jsonl](questions.multi.jsonl), written by Claude (Sonnet 5.5) in the worker's session. Scoring: `multichunk.py score`, 2,000 paired bootstrap resamples, seed 183. Run on a CPU, 2026-11-24; BM25 only.

**What was done.** 30 questions from spans of 2 chunks (12 questions), 3 chunks (14) and 4 chunks (4). That is 11% of the 268 scored questions of the checked single-sentence set and this one together , so the set is small. Gold is one group per required chunk: 1.12 chunks per group on average (the source chunk plus its overlap copies).

**Deviations from the pre-registration.** Spans 0 and 17 were skipped, with no question written: span 0 holds a family-tree table (chunk 268) and span 17 the verse of the Bình Ngô đại-cáo (chunk 308); the next spans of the seeded draw were used instead, as the pre-registration says. Spans 32 and 33 were read but not used because 30 questions had been reached. The closed-book filter was not done (pre-registered as not done). The scoring comparison across arms was not done (see "Not done").

## BM25 alone, 30 questions, 95% CI

| Metric | BM25 alone | Random ranking |
|---|---|---|
| Recall@1 | 33.3 (27.2-38.9) | 3.9 (0.0-8.3) |
| Recall@5 (headline) | **68.9 (58.9-78.6)** | 5.6 (1.1-11.1) |
| Recall@10 | 84.4 (76.1-91.7) | 8.3 (2.8-14.4) |
| Hit@1 | 83.3 (70.0-93.3) | 10.0 (0.0-20.0) |
| Hit@5 | 96.7 (90.0-100) | 13.3 (3.3-26.7) |
| All@5 (every required chunk in the top 5) | 36.7 (20.0-53.3) | 0.0 |
| All@10 | 63.3 (46.7-80.0) | 0.0 |

Recall@5 by number of required chunks (point estimates; 12, 14 and 4 questions): 2 chunks 83.3, 3 chunks 61.9, 4 chunks 50.0. BM25 minus random, Recall@5: +63.3 (53.1 to 73.6).

## What it shows (and does not)

- **Hit@5 hides most of the gap.** BM25 finds at least one required chunk for 96.7% of the questions, but all required chunks in the top 5 for only 36.7%, and on average 68.9% of the required chunks. On the single-sentence set the same retriever's Hit@5 is 91.8% (seen) and 86.1% (blind) (book-retrieval.md); the multi-chunk Hit@5 is not lower, because a question that names several things gives BM25 more words to match. Recall@5, the measure the issue asked for, is 28 points lower than Hit@5.
- **More required chunks, lower Recall@5** (83 → 62 → 50 points), as expected, but the 4-chunk group has 4 questions and its interval is not usable.
- **The questions copy the book's words.** Mean word overlap of a question with the chunks of its span is 0.90, above the single-sentence set's seen questions (0.78) and well above its blind ones (0.67). They were written with the chunks in view and joined several facts into one sentence, so they favour keyword search. A lexical arm is flattered; the dense arms, which this set is meant to separate, are not measured here.
- **Facts are bundled, not reasoned over.** Within a span the facts come from one chapter but are mostly unrelated to each other (a date, a place name, a number); few questions need the chunks to be *combined* (compare, follow a cause). The set tests gathering, not synthesis. A later set should draw spans that share a topic.

## Not done

- **Arms 3, 4, 5** (bge-m3, bge-m3 + BM25 with RRF, plus the reranker) need the embedding and reranker models on a GPU; this machine has a GTX 1060 and no room for the models. The issue's done-when item "says how the arms rank compared with the single-sentence set" is **open**. To finish it, `bench.py` has to write each arm's top-10 chunk ids per question to a JSON file (`{id: [chunk ids]}`) for `questions.multi.jsonl`; `multichunk.py score FILE` then scores it.
- **Closed-book filter**, human check of the flags and the control sample ([review-183.md](review-183.md)), and the leakage guard against the dense arms. The leakage guard that needs no model ran: no question is contained in a chunk.
- **Limits.** 30 questions, one book, one writer that is also the self-reviewer, BM25 only; intervals are wide (±10 points).
