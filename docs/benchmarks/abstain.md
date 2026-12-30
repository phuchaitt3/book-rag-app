# Abstaining on questions the book does not answer (#222)

The chat endpoint used to answer every question. It now replies with a fixed "not found" text, without calling the model, when the best passage scores under a threshold. This note records how the threshold was measured and what it costs.

## Current default (#428, 2026-12-20): the F1 cut-off 0.6929. Read this first.

**This is the newest and best-supported result; where an [older result](abstain-history.md) quotes the 0.2557 cut-off, this one is the shipped setting.** The default reranker cut-off is **0.6929**, the cut-off that maximises F1 on the dev half of the [#375 pool](abstain-history.md#update-2026-12-10-375-the-cut-off-re-evaluated-on-a-dev-and-a-test-split) (refusal is the positive class; answerable questions in original wording; ties go to the lowest cut-off). The rule was written in [f1_cut.py](../../experiments/abstain/f1_cut.py) before any test number was computed (the 2% rule's test numbers were already known, so it is not fully blind). Reported once on the test half (seed 375; 68 unanswerable and 104 answerable questions, split by source passage):

| Test half | Result |
|---|---|
| Unanswerable questions refused (recall) | **80.9%** (55 of 68; Wilson 95% 70.0 to 88.5) |
| Answerable questions wrongly refused | **4.8%** (5 of 104; Wilson 2.1 to 10.8) |
| Precision / F1 / accuracy / MCC | 91.7% / 85.9% / 89.5% / 0.78 |
| Same cut-off on reworded answerable questions | 16.3% wrongly refused (17 of 104) |
| The replaced 0.2557 on the same half | 67.6% recall, 2.9% wrongly refused (F1 about 78.6%) |

Spread over 20 other split seeds: cut-off 0.696 to 0.870, recall 79.4% to 97.1% (median 92.6%), wrongly refused 4.8% to 12.5%, F1 82.1% to 94.3%. One split can land anywhere in these ranges, so quote the interval, not the point. Reproduce: `uv run python experiments/abstain/f1_cut.py` (offline, reads the saved scores, runs no model). See "Limits" below: one book, model-written questions, no real-user query, 68 unanswerable test questions. These figures are scores on saved retrieval runs; the answer quality of the shipped 0.5B model is not measured here (#287).

**Re-measured after the BM25 parameter fix (#436, 2026-12-22).** The scores behind this table were taken before commit `65030e0`, when the app ran BM25 with k1 and b read as 1 and 0. New scores on the fixed app give the same three test-half counts at 0.6929: 55 of 68 refused, 5 of 104 wrongly refused, 17 of 104 on reworded questions. The cut-off was not re-tuned; the other rows and the split-seed ranges were not recomputed. Details: [e2e-real-model.md](e2e-real-model.md#re-measurement-after-the-bm25-parameter-fix-436).

**Re-measured with the pg_textsearch keyword search (#461, 2026-12-23).** The reranker scores the fused list, which holds keyword results, so the refusal figures depend on the keyword search. New scores on the new search give the same three counts at 0.6929: 55 of 68 refused, 5 of 104 wrongly refused, 17 of 104 on reworded questions. The cut-off was not re-tuned. **Not re-measured:** every figure without the reranker (the fused threshold 0.0299, in the [history page](abstain-history.md)). The fused score is computed from the ranks in the two lists, so those figures describe the older keyword searches. Details: [e2e-real-model.md](e2e-real-model.md#re-measurement-with-the-pg_textsearch-keyword-search-461).

The printed resume figures "81% refused, 5% wrongly refused" are this run. Set `ABSTAIN_BELOW_RERANKED` to override the default (`-1` turns it off).

## Without the reranker (fused threshold 0.0299, still the default)

On the 136 new blind unanswerable questions of #291 (run 2026-12-10, before the two changes of keyword search named above), the app without the reranker abstains on **13.2%** (18 of 136; Wilson 95% 8.5 to 20.0) and on 1.9% of 208 blind answerable ones (4 of 208; Wilson 0.8 to 4.8). It is a weak guard; turning the reranker on is what makes abstaining useful. [Full table](abstain-history.md#result-of-291).

## What the 44 misses retrieved (#372, 2026-12-20)

**Question.** In the #291 run (old cut-off 0.2557, since replaced) 44 of the 136 unanswerable questions (set U) were not refused. Were they on topic with no answer, or did the book answer them after all? No threshold, question or score was changed; this reads the retrieval only.

**Method.** The 44 questions were run through retrieval only (no model) on the same book (SHA-256 `e343ad1e`, 392 chunks); the top score of each matches the #291 run within 0.0006. A Claude Sonnet 5.5 subagent read all 5 passages of each and gave one label: `on-topic-no-answer`, `contains-answer` (the test label is wrong; only if a passage states the answer as asked), `unrelated` or `other`. The reading rule was fixed first: a false-premise question whose passage names a different fact is `on-topic-no-answer`. The assistant re-read 8 of the 44 against their passages and found no wrong label; one label was changed by the owner's decision (below). **The owner has not yet checked the labels** (10 are to be checked). Labels and one-line reasons: [labels-372.json](../../experiments/abstain/labels-372.json); the retrieved text is public-domain book text but is kept out of the repository. Intervals are Wilson 95%.

| Label | n of 44 | Share (Wilson 95%) |
|---|---|---|
| on-topic-no-answer (the test label is right) | 42 | 95.5% (84.9 to 98.7) |
| contains-answer (the test label is wrong) | 1 | 2.3% (0.4 to 11.8) |
| unrelated | 1 | 2.3% (0.4 to 11.8) |
| other | 0 | 0.0% |

- **The one label error** is `u3-present-17` ("Ngày nay sông Bạch Đằng thuộc ranh giới của những quận huyện nào?"). A footnote on page 209 says the river "now" lies in huyện Thụy-nguyên, tỉnh Kiến-an. The owner read "ngày nay" as the time the book was written (not 2026), so the book answers it (with one district where the question says "districts"). Wording such as "ngày nay" and "bây giờ" is ambiguous for a history book written in the 1920s, which makes the "present" pattern a weak test of abstaining; it is the only pattern question with a label error here. Two follow-ups: answers to present-tense questions should name the book's time (#433), and the present-pattern questions should say which present they mean (#434).
- **The one unrelated** is `u3-later-00` (Nguyễn Huệ's reign name and year): the book seems to stop before the Tây Sơn, and the passages are about other rulers.
- **Recomputed without the label error** (same thresholds, as #372 asks): set U is 135 questions. At the replaced 0.2557 the app refuses 68.1% (92 of 135; 59.9 to 75.4), against 67.6% of 136 before. On the test half, where this question sits (its score 0.760, so it was not refused at 0.6929), the default refuses 82.1% of unanswerable questions (55 of 67; 71.3 to 89.4), against 80.9% (55 of 68) before. These are 1-question changes inside intervals about 18 points wide.

By pattern (n is the number of the 44; the last column is how many of them also pass, that is are not refused by, the default 0.6929):

| Pattern | n | Labels | Not refused at 0.6929 |
|---|---|---|---|
| false-premise | 19 | 19 on-topic-no-answer | 12 |
| near-miss | 11 | 11 on-topic-no-answer | 5 |
| figures | 5 | 5 on-topic-no-answer | 3 |
| private | 5 | 5 on-topic-no-answer | 2 |
| present | 2 | 1 on-topic-no-answer, 1 contains-answer | 1 |
| later | 2 | 1 on-topic-no-answer, 1 unrelated | 0 |
| **All** | 44 | 42 / 1 / 1 | **23** (52.3%; 37.9 to 66.2) |

Of the 42 on-topic misses, 22 (52.4%; 37.7 to 66.6) are still not refused at 0.6929; the one label error also passes it, and the unrelated one does not. Pattern counts of 2 to 19 are descriptive only.

**What it shows.**
- The misses are what the [#291 result](abstain-history.md#result-of-291) guessed: questions that stay on the book's topic. In 42 of 44 the passage is about the same people and events and lacks the fact asked for (a different dynasty or year for a false premise; "wood tipped with iron" with no species; a temple at Hương-lãm with no name). A relevance score cannot tell this from an answer, so a better cut-off does not remove these misses: 22 of the 42 still pass 0.6929. Catching them needs a check on the answer itself (for example the model or a checker saying the passage does not contain it), which is not built or measured.
- The test labels hold: 1 of 44 is wrong, so the 136-question set is not mostly mislabelled. This is one model's reading checked by 8 re-reads; the owner's check of 10 is still to come.

**Limits.** One reader (a Sonnet 5.5 subagent), 8 re-reads by the assistant, owner check pending. The 20 abstained questions that were also retrieved are not labelled. One book, one run.

## What changed in the app

- `POST /books/{id}/chat`: if the first passage's score is under the threshold for its scale, the stream is `citations` (empty), one `token` (the fixed reply), `done` with `abstained: true`; the model is not called. An empty search result (no passage at all) also abstains. Every `done` now carries `abstained`, and every citation carries its `score` (OpenAPI and the web types are regenerated, ADR 0007).
- The reranker's score and the fused (RRF) score are on different scales, so there are two settings; a passage knows which one scored it (`RetrievedChunk.reranked`), so a reranker failure that falls back to the fused order is judged against the fused threshold.
- Metric `chat_abstentions_total{reason="no_passages"|"low_score"}`.
- `evals/answer_eval.py` reports the abstain rate on unanswerable questions and the false-abstain rate on answerable ones, each with a bootstrap 95% interval (its default `KINDS` is now `blind,unanswerable`).
- Fake-provider tests: `apps/api/tests/test_abstain.py`, `test_chat.py`, `test_answer_eval.py`.

## Test set

`experiments/book-testset/questions.jsonl` had 25 generated unanswerable questions, all of one type (modern archaeology the book predates). No API was called for this task. 15 more were **written by hand** by the agent that did the task (not by a model API, and not reviewed by the user): 6 about events after the book (Tây Sơn, Gia Long, the French conquest, Điện Biên Phủ), 2 about other countries, and 7 near-misses that share keywords with the book (Hai Bà Trưng's temple today, the Bạch Đằng river's length, Lý Công Uẩn in a TV series, and so on). They are the rows with `generator: "hand-written"`. All 40 now carry `answerable: false` and a `split` (alternating seen and blind within each group): 21 seen, 19 blind. The answerable questions are the 208 seen and 208 blind ones as before.

## Conditions of the #291 run

- Book: the same PDF as above (SHA-256 `e343ad1e6b144e13d6ae1db6ef7438b0e97fc4e06ff7f563bb2a4a404f188167`, 338 pages), ingested through the app on 2026-12-10: job succeeded, 392 chunks, all embedded, 285 s. The stand-in PDF (261 pages, [build_pdf_from_html.py](../../experiments/e2e/build_pdf_from_html.py)) was **not** used; the real file was still on disk.
- Machine: Windows 11 laptop (Lenovo Legion Y540), GTX 1660 Ti 6 GB, 16 GB RAM, in **night mode: GPU clock capped at 1350 MHz, CPU turbo off** (the scores do not depend on it; the retrieval time does: about 3.3 s a question with the reranker). bge-m3 through Ollama; reranker `BAAI/bge-reranker-v2-m3` on TEI `turing-1.9.4`, depth 20, fp32, the same image and weights as #222. No shim, no other runtime.
- API: fake LLM (the stream stops after the `citations` event), `CHAT_RATE_LIMIT=0`, `ABSTAIN_BELOW_RERANKED=-1` and `ABSTAIN_BELOW_FUSED=-1` (off; an empty value fails validation in Compose). Compose project `abstain291`, one ingested book for both arms; the stack was stopped and restarted without the reranker service for the second arm. The API log of the reranker-on arm holds no reranker failure or timeout, and all 632 questions returned a passage.
- Questions: the 136 + 40 of [questions.abstain.jsonl](../../experiments/abstain/questions.abstain.jsonl) plus the 456 of the #222 book test set, all scored, none skipped. The reranker-off arm needed no retry; its first attempt stopped on one 503 (the API's 20 s retrieval timeout) and the script now retries up to 3 times and records `tries`.
- Code: `main` at `743d249` merged into `task/291-abstain`; the scoring scripts are those of commit `602d9a8`. Date: 2026-12-10.
- **Status: model-reviewed, human-checked (quick check by the owner, 2026-12-10).** The questions were written by Claude (Sonnet 5.5) and reviewed by a Claude Opus subagent. The owner checked the 30-item sample ([human-sample-291.md](../../experiments/abstain/human-sample-291.md), "Owner's marks"): **0 of 21 sampled U items were marked answerable**, under the pre-registered limit of more than 10% (3 of 21), so no question was removed and the numbers above were not recomputed. The check was quick and, for most items, the word-overlap passage shown was unrelated to the question, so it confirms "no contradiction found" more than "each label proven".

## Limits

- No real-user query is in the pool. The answerable questions come from DeepSeek (written with the passage in view) and the unanswerable ones from Claude Sonnet 5.5, reviewed by an Opus subagent (set U was spot-checked by the owner, 21 items); a classifier could separate the classes by writing style rather than by the passage, unmeasured.
- The original wording shares the passage's keywords, which flatters the answerable side; the reworded row is the harsher case; real users are somewhere between, unknown.
- One book, one retrieval stack, scores from one run; test has 68 unanswerable questions (8 to 10 per pattern), so intervals are wide and per-pattern recall is descriptive.
- The model was not run: this measures the retrieval-stage decision, not answer quality.
- More on how the questions relate to the book: [limits of the earlier runs](abstain-history.md#limits).

## Reproduce

```sh
# ingest the book as in e2e-real-model.md, then, with the API's abstain thresholds off:
BOOK_ID=<uuid> LABEL=rerank uv run python experiments/e2e/abstain_scores.py
MAX_FALSE_ABSTAIN=0.02 uv run python experiments/e2e/abstain_threshold.py rerank no-rerank

# #375: pool and split (seed 375), then the dev/test analysis; needs only the saved scores
uv run python experiments/abstain/build_pool.py
uv run python experiments/abstain/analyse_375.py
```

## Earlier results

- **#222 (2026-11-14), cut-off 0.2557: replaced** by the current default. [Method, tables and conditions](abstain-history.md#method).
- **#291 (2026-12-10), at 0.2557:** its reranker-on rates are replaced; its questions are in use. Its rule, fixed before the run, was not met. [Result](abstain-history.md#result-of-291).
- **#375 (2026-12-10), two operating points: replaced** by the F1 cut-off; its question pool and test half are the current ones. [Evaluation](abstain-history.md#update-2026-12-10-375-the-cut-off-re-evaluated-on-a-dev-and-a-test-split).
