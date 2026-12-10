# Abstaining on questions the book does not answer (#222)

The chat endpoint used to answer every question. It now replies with a fixed "not found" text, without calling the model, when the best passage scores under a threshold. This note records how the threshold was measured and what it costs.

**Result of the larger run (#291, 2026-12-10; status: model-reviewed, human-checked (owner's quick check, 2026-12-10)).** On **136 new blind, fully unanswerable questions** (set U), the app with the reranker on and the shipped threshold abstains on **67.6%** (92 of 136; Wilson 95% 59.4 to 74.9; bootstrap 59.6 to 75.7). The pre-registered rule ("good" = Wilson lower bound at least 85%) is **not met**: the lower bound is 59.4%. Without the reranker it abstains on **13.2%** (18 of 136; Wilson 8.5 to 20.0). The old "100% of 19" is not a general claim: on this stack the same 19 questions still abstain at 100% (19 of 19), so the stack matches the old run and the difference is the questions. The weak patterns are false-premise questions (1 of 20) and near-misses (5 of 16). On the 40 partly answered questions (set P, reported on its own) the reranker-on app abstained on 0. Details in "Result of #291" below; the paragraph after this one is the #222 result, kept as it was.

**Result (#222).** With the reranker on, a threshold of **0.2557** on the reranker's score makes the app abstain on **100%** of the blind unanswerable questions (19 of 19; the bootstrap interval is degenerate at 100-100, so read it as "at least about 85%" by the rule of three) and falsely abstain on **5.3%** (2.4-8.7) of the 208 blind answerable ones. Without the reranker the fused score separates the two sets much worse: at **0.0299** it abstains on **21.1%** (5.3-42.1) of the blind unanswerable questions and falsely on **4.3%** (1.9-7.2) of the answerable ones. Both are the shipped defaults (`ABSTAIN_BELOW_RERANKED`, `ABSTAIN_BELOW_FUSED`; an empty value turns one off).

## What changed in the app

- `POST /books/{id}/chat`: if the first passage's score is under the threshold for its scale, the stream is `citations` (empty), one `token` (the fixed reply), `done` with `abstained: true`; the model is not called. An empty search result (no passage at all) also abstains. Every `done` now carries `abstained`, and every citation carries its `score` (OpenAPI and the web types are regenerated, ADR 0007).
- The reranker's score and the fused (RRF) score are on different scales, so there are two settings; a passage knows which one scored it (`RetrievedChunk.reranked`), so a reranker failure that falls back to the fused order is judged against the fused threshold.
- Metric `chat_abstentions_total{reason="no_passages"|"low_score"}`.
- `evals/answer_eval.py` reports the abstain rate on unanswerable questions and the false-abstain rate on answerable ones, each with a bootstrap 95% interval (its default `KINDS` is now `blind,unanswerable`).
- Fake-provider tests: `apps/api/tests/test_abstain.py`, `test_chat.py`, `test_answer_eval.py`.

## Test set

`experiments/book-testset/questions.jsonl` had 25 generated unanswerable questions, all of one type (modern archaeology the book predates). No API was called for this task. 15 more were **written by hand** by the agent that did the task (not by a model API, and not reviewed by the user): 6 about events after the book (Tây Sơn, Gia Long, the French conquest, Điện Biên Phủ), 2 about other countries, and 7 near-misses that share keywords with the book (Hai Bà Trưng's temple today, the Bạch Đằng river's length, Lý Công Uẩn in a TV series, and so on). They are the rows with `generator: "hand-written"`. All 40 now carry `answerable: false` and a `split` (alternating seen and blind within each group): 21 seen, 19 blind. The answerable questions are the 208 seen and 208 blind ones as before.

## Method

<!-- numcheck: ok: n is given in "Test set" and "Trade-off tables" -->

[abstain_scores.py](../../experiments/e2e/abstain_scores.py) posts every question to the running app, stops after the `citations` event (the model is not called) and records the top passage's score, with the abstain thresholds off. [abstain_threshold.py](../../experiments/e2e/abstain_threshold.py) then picks the threshold on the **seen** split only (the highest cut with at most 2% of the seen answerable questions under it) and reports both splits. Intervals are bootstrap 95% (10,000 resamples, seed 222, the answerable and unanswerable questions resampled separately). Raw output: [abstain-scores-rerank.json](../../experiments/e2e/results/abstain-scores-rerank.json), [abstain-scores-no-rerank.json](../../experiments/e2e/results/abstain-scores-no-rerank.json), [abstain-threshold-max2.json](../../experiments/e2e/results/abstain-threshold-max2.json), [abstain-threshold-max5.json](../../experiments/e2e/results/abstain-threshold-max5.json).

## Trade-off tables

Each row is a cut taken at a quantile of the seen answerable questions' scores. The chosen row is in bold. "Abstain" is the share of unanswerable questions under the cut (higher is better), "false abstain" the share of answerable ones (lower is better).

Reranker on (reranker score, 0 to 1):

| Threshold | Seen abstain (n=21) | Seen false abstain (n=208) | Blind abstain (n=19) | Blind false abstain (n=208) |
|---|---|---|---|---|
| 0.0643 | 66.7% (47.6-85.7) | 0.0% | 73.7% (52.6-89.5) | 1.4% (0.0-3.4) |
| **0.2557** | 90.5% (76.2-100.0) | 1.9% (0.5-3.8) | 100.0% | 5.3% (2.4-8.7) |
| 0.6959 | 100.0% | 4.8% (1.9-7.7) | 100.0% | 17.8% (12.5-23.1) |
| 0.8705 | 100.0% | 9.6% (5.8-13.9) | 100.0% | 31.2% (25.0-37.5) |
| 0.9390 | 100.0% | 19.7% (14.4-25.0) | 100.0% | 42.8% (36.1-49.5) |

Reranker off (fused RRF score, at most 0.0328):

| Threshold | Seen abstain | Seen false abstain | Blind abstain | Blind false abstain |
|---|---|---|---|---|
| 0.02908 | 23.8% (4.8-42.9) | 0.0% | 5.3% (0.0-15.8) | 2.4% (0.5-4.8) |
| **0.02991** | 33.3% (14.3-52.4) | 1.9% (0.5-3.8) | 21.1% (5.3-42.1) | 4.3% (1.9-7.2) |
| 0.03101 | 38.1% (19.0-57.1) | 4.8% (2.4-7.7) | 42.1% (21.1-63.2) | 8.2% (4.8-12.0) |
| 0.03151 | 47.6% (28.6-66.7) | 9.1% (5.3-13.5) | 57.9% (36.8-78.9) | 16.8% (12.0-22.1) |
| 0.03202 | 57.1% (38.1-76.2) | 17.3% (12.0-22.6) | 73.7% (52.6-89.5) | 26.4% (20.7-32.7) |

## What the run showed

<!-- numcheck: ok: n is given in "Test set" and the Result paragraph -->

- **The reranker score separates the two sets; the fused score barely does.** The fused score is a rank-based sum, so a question with no good passage still gets about 0.0328 when both searches rank the same chunk first. The reranker scores relevance, so it gives a clear gap (median top score 0.97 for the blind answerable questions against 0.02 for the blind unanswerable ones; the highest blind unanswerable score is 0.172).
- **The seen split is optimistic about false abstains.** The first rule (at most 5% false abstain on seen) gave 4.8% on seen but 17.8% on blind, because the blind questions are everyday rewrites and score lower. The shipped value uses the stricter 2% rule. That choice was made after seeing the blind numbers of the 5% rule, so the blind figures of the 2% row are not fully untouched; both rows are in the table.
- **Without the reranker the default is a weak guard.** At the fused threshold 0.0299 it catches about a fifth of the unanswerable questions at a 4% false-abstain cost. Turning the reranker on is what makes abstaining useful.

## Update 2026-11-24 (#291): larger blind set built, re-measurement not yet done

The 19-question result above still stands as the only measurement. #291 pre-registered a replacement ([PREREG-291.md](../../experiments/abstain/PREREG-291.md), committed before any question was drafted) and built the questions: **136 fully unanswerable** (7 patterns, 16 to 20 each) and **40 partly answered**, written blind by Claude (Sonnet 5.5) and reviewed by a different model (Claude Opus subagent, which dropped 4 of 140 and 1 of 41 drafts; every verdict is in [review-291.md](../../experiments/abstain/review-291.md)). No person has checked them yet: the 30-item sample for the owner (about 10 minutes) is [human-sample-291.md](../../experiments/abstain/human-sample-291.md), so the set is **model-reviewed, human check pending**.

### Result of #291

Run 2026-12-10 on the real PDF of #222 (not the stand-in), thresholds unchanged (0.2557 reranker score, 0.0299 fused score), by [analyse_291.py](../../experiments/abstain/analyse_291.py) from [abstain-scores-291-rerank.json](../../experiments/e2e/results/abstain-scores-291-rerank.json) and [abstain-scores-291-no-rerank.json](../../experiments/e2e/results/abstain-scores-291-no-rerank.json) (summary: [abstain-291-summary.json](../../experiments/e2e/results/abstain-291-summary.json)). Abstain = the top passage scores under the threshold of its arm. Intervals: Wilson 95% (the one the rule uses) and bootstrap 95% (10,000 resamples, seed 222).

| Set | n | Reranker on (0.2557) | Reranker off (0.0299) |
|---|---|---|---|
| **U: unanswerable, new, blind (abstain is right)** | 136 | **67.6%** (92/136; Wilson 59.4-74.9; bootstrap 59.6-75.7) | 13.2% (18/136; Wilson 8.5-20.0) |
| P: partly answered (reported alone; no rule) | 40 | 0.0% (0/40; Wilson 0.0-8.8) | 0.0% (0/40; Wilson 0.0-8.8) |
| Answerable, blind (false abstain; abstain is wrong) | 208 | 4.8% (10/208; Wilson 2.6-8.6) | 1.9% (4/208; Wilson 0.8-4.8) |
| Answerable, seen | 208 | 1.4% (3/208; Wilson 0.5-4.2) | 1.9% (4/208; Wilson 0.8-4.8) |
| Old unanswerable, blind (the #222 set, check only) | 19 | 100.0% (19/19; Wilson 83.2-100.0) | 21.1% (4/19; Wilson 8.5-43.3) |

**Rule of PREREG-291.md section 4** (reranker on, set U, good iff Wilson lower bound >= 85%): lower bound 59.4%, so **not good**. A worse rate than the 19-question run is a valid finish and is reported as it is.

U by pattern, reranker on (descriptive only, 16 to 20 questions each):

| Pattern | n | Abstain (Wilson 95%) |
|---|---|---|
| abroad | 20 | 100.0% (83.9-100.0) |
| later | 20 | 90.0% (69.9-97.2) |
| present | 20 | 90.0% (69.9-97.2) |
| figures | 20 | 75.0% (53.1-88.8) |
| private | 20 | 75.0% (53.1-88.8) |
| near-miss | 16 | 31.2% (14.2-55.6) |
| false-premise | 20 | 5.0% (0.9-23.6) |

**What it shows.**
- The score guard catches questions that are off the book's topic (events abroad, later events, the present) and misses questions that stay on topic: for a false-premise or near-miss question the retrieved passage is about the same people and events, so its reranker score is high (set U's highest top score is 0.985, its median 0.041). A relevance threshold cannot tell "the passage is about this" from "the passage answers this".
- The old set looked perfect because it was mostly off-topic. Its 19 blind questions pass on this stack again (19 of 19); they were the easy patterns.
- Set P: the top passage scored 0.735 or higher on every one (median 0.96), so the app never abstains and passes the answerable half through. Whether the generated answer then invents the missing half is not measured here (no model was run); that is the risk named in the pre-registration.
- The reranker-off numbers for this run differ a little from #222 (21.1% on the old 19 is the same; the false-abstain rate is 1.9% against 4.3% before), probably because the full-text leg changed to BM25 (#204) after the #222 scores were first collected (not checked).
- Nothing was tuned on any question of sets U or P; the thresholds are those of #222.

## Conditions

Book: the Wikisource PDF of *Việt Nam sử lược*, Quyển I, SHA-256 `e343ad1e6b144e13d6ae1db6ef7438b0e97fc4e06ff7f563bb2a4a404f188167` (the copy fetched for #241; a new fetch returned HTTP 500 on 2026-11-14), 338 pages, 392 chunks. Machine: Windows 11 laptop, GTX 1660 Ti 6 GB, 16 GB RAM. bge-m3 through Ollama; reranker `BAAI/bge-reranker-v2-m3` on TEI `turing-1.9.4`, depth 20, fp32. The API ran with the fake LLM and `CHAT_RATE_LIMIT=0`; its log shows no reranker failure. One Compose project and one ingested book served both arms (the API was recreated with `RERANKER_PROVIDER=none` for the second). Date: 2026-11-14. Code: commit `895fce9` on `task/222-abstain` (based on `main` at `13b1130`), the same code except that the two thresholds were still unset (off) when the scores were collected, which the scores do not depend on.

## Conditions of the #291 run

- Book: the same PDF as above (SHA-256 `e343ad1e6b144e13d6ae1db6ef7438b0e97fc4e06ff7f563bb2a4a404f188167`, 338 pages), ingested through the app on 2026-12-10: job succeeded, 392 chunks, all embedded, 285 s. The stand-in PDF (261 pages, [build_pdf_from_html.py](../../experiments/e2e/build_pdf_from_html.py)) was **not** used; the real file was still on disk.
- Machine: Windows 11 laptop (Lenovo Legion Y540), GTX 1660 Ti 6 GB, 16 GB RAM, in **night mode: GPU clock capped at 1350 MHz, CPU turbo off** (the scores do not depend on it; the retrieval time does: about 3.3 s a question with the reranker). bge-m3 through Ollama; reranker `BAAI/bge-reranker-v2-m3` on TEI `turing-1.9.4`, depth 20, fp32, the same image and weights as #222. No shim, no other runtime.
- API: fake LLM (the stream stops after the `citations` event), `CHAT_RATE_LIMIT=0`, `ABSTAIN_BELOW_RERANKED=-1` and `ABSTAIN_BELOW_FUSED=-1` (off; an empty value fails validation in Compose). Compose project `abstain291`, one ingested book for both arms; the stack was stopped and restarted without the reranker service for the second arm. The API log of the reranker-on arm holds no reranker failure or timeout, and all 632 questions returned a passage.
- Questions: the 136 + 40 of [questions.abstain.jsonl](../../experiments/abstain/questions.abstain.jsonl) plus the 456 of the #222 book test set, all scored, none skipped. The reranker-off arm needed no retry; its first attempt stopped on one 503 (the API's 20 s retrieval timeout) and the script now retries up to 3 times and records `tries`.
- Code: `main` at `743d249` merged into `task/291-abstain`; the scoring scripts are those of commit `602d9a8`. Date: 2026-12-10.
- **Status: model-reviewed, human-checked (quick check by the owner, 2026-12-10).** The questions were written by Claude (Sonnet 5.5) and reviewed by a Claude Opus subagent. The owner checked the 30-item sample ([human-sample-291.md](../../experiments/abstain/human-sample-291.md), "Owner's marks"): **0 of 21 sampled U items were marked answerable**, under the pre-registered limit of more than 10% (3 of 21), so no question was removed and the numbers above were not recomputed. The check was quick and, for most items, the word-overlap passage shown was unrelated to the question, so it confirms "no contradiction found" more than "each label proven".

## Limits

One book, one machine, one run per arm, no repeats. The 19 blind unanswerable questions of #222 are few and mostly off-topic, so their 100% is not evidence of 100%; the 136 questions of #291 replace them as the number to quote, with the wide per-pattern intervals above (16 to 20 questions each). The 136 are model-written and model-reviewed, and only a sample of 21 was checked by a person (quickly), so some near-miss and false-premise questions may still be answered by a passage nobody read; a question that is in fact answerable is not a miss, so removing such questions can only raise the rate on the questions that remain; to lift the Wilson lower bound to 85% about 35 of the 44 missed questions would have to be flagged answerable. The blind answerable questions are rewrites of the seen ones from the same chunks, so the two splits are not independent. The generated unanswerable questions share one pattern and 15 are hand-written by the agent, so they may be easier or harder than real out-of-scope questions. Partly answered questions are reported separately (0 of 40 abstained). The model was not run: this measures the retrieval-stage decision, not answer quality, and the Qwen 0.5B default may still refuse or hedge on questions the guard lets through (#287).

The check does not say how the questions relate to the book. In the owner's sample of 30, the closest passage by word overlap (a labelling aid, not the app's retrieval) was unrelated to the question for most items. It was on the same topic without the answer for private-06 and private-18 (U) and for five of the nine P items; the owner called those the good test questions. Real use looks like those: retrieval returns a passage that is somewhat relevant but does not answer the question. The unrelated questions (for example abroad, 20 of 20 abstained) are easy and raise the headline rate, so 67.6% mixes easy and realistic cases. The patterns whose topic is in the book (near-miss 5 of 16, false-premise 1 of 20) are closer to real use. What the app's own retrieval returns for these questions was not saved, so how often it returns a partly relevant passage is not measured here. Some P questions are themselves flawed (p3-40 first part, p3-13 wrong premise); the owner kept their P label.

## Reproduce

```sh
# ingest the book as in e2e-real-model.md, then, with the API's abstain thresholds off:
BOOK_ID=<uuid> LABEL=rerank uv run python experiments/e2e/abstain_scores.py
MAX_FALSE_ABSTAIN=0.02 uv run python experiments/e2e/abstain_threshold.py rerank no-rerank
```
