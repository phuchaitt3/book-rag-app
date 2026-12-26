# Abstaining on questions the book does not answer (#222)

The chat endpoint used to answer every question. It now replies with a fixed "not found" text, without calling the model, when the best passage scores under a threshold. This note records how the threshold was measured and what it costs.

## Current default (#428, 2026-12-20): the F1 cut-off 0.6929. Read this first.

**This is the newest and best-supported result; where an older section below quotes the 0.2557 cut-off, this one is the shipped setting.** The default reranker cut-off is **0.6929**, the cut-off that maximises F1 on the dev half of the #375 pool (refusal is the positive class; answerable questions in original wording; ties go to the lowest cut-off). The rule was written in [f1_cut.py](../../experiments/abstain/f1_cut.py) before any test number was computed (the 2% rule's test numbers were already known, so it is not fully blind). Reported once on the test half (seed 375; 68 unanswerable and 104 answerable questions, split by source passage):

| Test half | Result |
|---|---|
| Unanswerable questions refused (recall) | **80.9%** (55 of 68; Wilson 95% 70.0 to 88.5) |
| Answerable questions wrongly refused | **4.8%** (5 of 104; Wilson 2.1 to 10.8) |
| Precision / F1 / accuracy / MCC | 91.7% / 85.9% / 89.5% / 0.78 |
| Same cut-off on reworded answerable questions | 16.3% wrongly refused (17 of 104) |
| The shipped 0.2557 on the same half | 67.6% recall, 2.9% wrongly refused (F1 about 78.6%) |

Spread over 20 other split seeds: cut-off 0.696 to 0.870, recall 79.4% to 97.1% (median 92.6%), wrongly refused 4.8% to 12.5%, F1 82.1% to 94.3%. One split can land anywhere in these ranges, so quote the interval, not the point. Reproduce: `uv run python experiments/abstain/f1_cut.py` (offline, reads the saved scores, runs no model). Limits are those of the #375 section: one book, model-written questions, no real-user query, 68 unanswerable test questions. These figures are scores on saved retrieval runs; the answer quality of the shipped 0.5B model is not measured here (#287).

**Re-measured after the BM25 parameter fix (#436, 2026-12-22).** The scores behind this table were taken before commit `65030e0`, when the app ran BM25 with k1 and b read as 1 and 0. New scores on the fixed app give the same three test-half counts at 0.6929: 55 of 68 refused, 5 of 104 wrongly refused, 17 of 104 on reworded questions. The cut-off was not re-tuned; the other rows and the split-seed ranges were not recomputed. Details: [e2e-real-model.md](e2e-real-model.md#re-measurement-after-the-bm25-parameter-fix-436).

**Re-measured with the pg_textsearch keyword search (#461, 2026-12-23).** The reranker scores the fused list, which holds keyword results, so the refusal figures depend on the keyword search. New scores on the new search give the same three counts at 0.6929: 55 of 68 refused, 5 of 104 wrongly refused, 17 of 104 on reworded questions. The cut-off was not re-tuned. **Not re-measured:** every figure without the reranker (the fused threshold 0.0299, in the sections below). The fused score is computed from the ranks in the two lists, so those figures describe the older keyword searches. Details: [e2e-real-model.md](e2e-real-model.md#re-measurement-with-the-pg_textsearch-keyword-search-461).

The printed resume figures "81% refused, 5% wrongly refused" are this run. Set `ABSTAIN_BELOW_RERANKED` to override the default (`-1` turns it off).

**Result of the larger run (#291, 2026-12-10; status: model-reviewed, human-checked (owner's quick check, 2026-12-10)).** On **136 new blind, fully unanswerable questions** (set U), the app with the reranker on and the shipped threshold abstains on **67.6%** (92 of 136; Wilson 95% 59.4 to 74.9; bootstrap 59.6 to 75.7). The pre-registered rule ("good" = Wilson lower bound at least 85%) is **not met**: the lower bound is 59.4%. Without the reranker it abstains on **13.2%** (18 of 136; Wilson 8.5 to 20.0). The old "100% of 19" is not a general claim: on this stack the same 19 questions still abstain at 100% (19 of 19), so the stack matches the old run and the difference is the questions. The weak patterns are false-premise questions (1 of 20) and near-misses (5 of 16). On the 40 partly answered questions (set P, reported on its own) the reranker-on app abstained on 0. Details in "Result of #291" below; the paragraph after this one is the #222 result, kept as it was.

**Dev/test re-evaluation (#375, 2026-12-10).** With the cut-off chosen on a dev half and reported once on a test half (questions split by source passage), a cut-off allowing 2% of dev answerable questions to be refused gives, on the test half, **79.4%** recall on unanswerable questions (95% 69.1 to 88.2) at a **4.8%** false-positive rate (1.0 to 9.6), 104 answerable and 68 unanswerable test questions, original wording; on reworded questions the same cut-off refuses 16.3% of answerable ones. No real-user queries; see "Update 2026-12-10 (#375)". The shipped cut-off is unchanged.

**Result (#222).** With the reranker on, a threshold of **0.2557** on the reranker's score makes the app abstain on **100%** of the blind unanswerable questions (19 of 19; the bootstrap interval is degenerate at 100-100, so read it as "at least about 85%" by the rule of three) and falsely abstain on **5.3%** (2.4-8.7) of the 208 blind answerable ones. Without the reranker the fused score separates the two sets much worse: at **0.0299** it abstains on **21.1%** (5.3-42.1) of the blind unanswerable questions and falsely on **4.3%** (1.9-7.2) of the answerable ones. Both are the shipped defaults (`ABSTAIN_BELOW_RERANKED`, `ABSTAIN_BELOW_FUSED`; an empty value turns one off).

## What the 44 misses retrieved (#372, 2026-12-20)

**Question.** In the #291 run (old cut-off 0.2557) 44 of the 136 unanswerable questions (set U) were not refused. Were they on topic with no answer, or did the book answer them after all? No threshold, question or score was changed; this reads the retrieval only.

**Method.** The 44 questions were run through retrieval only (no model) on the same book (SHA-256 `e343ad1e`, 392 chunks); the top score of each matches the #291 run within 0.0006. A Claude Sonnet 5.5 subagent read all 5 passages of each and gave one label: `on-topic-no-answer`, `contains-answer` (the test label is wrong; only if a passage states the answer as asked), `unrelated` or `other`. The reading rule was fixed first: a false-premise question whose passage names a different fact is `on-topic-no-answer`. The assistant re-read 8 of the 44 against their passages and found no wrong label; one label was changed by the owner's decision (below). **The owner has not yet checked the labels** (10 are to be checked). Labels and one-line reasons: [labels-372.json](../../experiments/abstain/labels-372.json); the retrieved text is public-domain book text but is kept out of the repository. Intervals are Wilson 95%.

| Label | n of 44 | Share (Wilson 95%) |
|---|---|---|
| on-topic-no-answer (the test label is right) | 42 | 95.5% (84.9 to 98.7) |
| contains-answer (the test label is wrong) | 1 | 2.3% (0.4 to 11.8) |
| unrelated | 1 | 2.3% (0.4 to 11.8) |
| other | 0 | 0.0% |

- **The one label error** is `u3-present-17` ("Ngày nay sông Bạch Đằng thuộc ranh giới của những quận huyện nào?"). A footnote on page 209 says the river "now" lies in huyện Thụy-nguyên, tỉnh Kiến-an. The owner read "ngày nay" as the time the book was written (not 2026), so the book answers it (with one district where the question says "districts"). Wording such as "ngày nay" and "bây giờ" is ambiguous for a history book written in the 1920s, which makes the "present" pattern a weak test of abstaining; it is the only pattern question with a label error here. Two follow-ups: answers to present-tense questions should name the book's time (#433), and the present-pattern questions should say which present they mean (#434).
- **The one unrelated** is `u3-later-00` (Nguyễn Huệ's reign name and year): the book seems to stop before the Tây Sơn, and the passages are about other rulers.
- **Recomputed without the label error** (same thresholds, as #372 asks): set U is 135 questions. At 0.2557 the app refuses 68.1% (92 of 135; 59.9 to 75.4), against 67.6% of 136 before. On the test half, where this question sits (its score 0.760, so it was not refused at 0.6929), the default refuses 82.1% of unanswerable questions (55 of 67; 71.3 to 89.4), against 80.9% (55 of 68) before. These are 1-question changes inside intervals about 18 points wide.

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
- The misses are what the #291 section guessed: questions that stay on the book's topic. In 42 of 44 the passage is about the same people and events and lacks the fact asked for (a different dynasty or year for a false premise; "wood tipped with iron" with no species; a temple at Hương-lãm with no name). A relevance score cannot tell this from an answer, so a better cut-off does not remove these misses: 22 of the 42 still pass 0.6929. Catching them needs a check on the answer itself (for example the model or a checker saying the passage does not contain it), which is not built or measured.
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

## Update 2026-12-10 (#375): the cut-off re-evaluated on a dev and a test split

**Why.** The shipped cut-off (0.2557) was set on the #222 questions and then judged on questions of the same book, passages included. #375 redoes the evaluation as one labelled pool split into a dev part and a test part, so each reported number comes from questions nothing was chosen on. It is arithmetic on the saved reranker scores of the #291 run ([abstain-scores-291-rerank.json](../../experiments/e2e/results/abstain-scores-291-rerank.json)); no model and no app ran, and the shipped cut-off and the app are unchanged.

**Pool** ([questions.pool.jsonl](../../experiments/abstain/questions.pool.jsonl), built by [build_pool.py](../../experiments/abstain/build_pool.py)): 344 questions, each labelled `answerable` (208, one per passage) or `unanswerable` (the 136 of set U, 7 patterns); the 19 old unanswerable, the 21 seen unanswerable and the 40 partly answered are left out. Split: answerable questions by source passage, 50/50, so a passage is entirely in dev or in test; unanswerable questions by pattern, 50/50 within each pattern. Dev: 104 answerable, 68 unanswerable. Test: 104 answerable, 68 unanswerable (39.5% unanswerable; precision, F1, accuracy and MCC depend on that share). The headline seed (375) was committed in the script before any test number was computed; 20 more seeds (1 to 20) show the spread.

**Which wording of the answerable questions.** The headline scores each answerable question in its **original wording** (written with the passage in view). The reworded copies were scored first and were meant to be the headline, as closer to real user wording; reading samples and the generator prompt ([generate.py](../../experiments/book-testset/generate.py): keep the names and the kind of answer, keep up to a third of the other words) showed they are the same question with some words swapped, so they lower word overlap but are not user-like, and no human check of their meaning exists. They stay as a labelled sensitivity row. The reworded numbers were computed before the switch; both are reported, so the choice cannot be read as picking the better one.

**Two operating points, each set on dev only and reported once on test** ([analyse_375.py](../../experiments/abstain/analyse_375.py), [results-375.json](../../experiments/abstain/results-375.json)). Refusal is the positive class. A: the highest cut-off with at most 2% of the dev answerable questions under it (the rule of `pick_threshold`). B: the lowest cut-off that refuses at least 80% of the dev unanswerable questions. The 2% is a policy number, not a finding, so both policies are shown and neither mistake is called worse. Intervals: bootstrap 95% (10,000 resamples, seed 375), by passage, cut-offs held fixed (so they show test-sampling noise, not the noise of choosing a cut-off; the seed spread below shows that).

| Test split, original wording (104 answerable, 68 unanswerable) | A: 2% of dev answerable | B: 80% of dev unanswerable |
|---|---|---|
| Cut-off, set on dev | 0.650 | 0.569 |
| TP / FN / FP / TN | 54 / 14 / 5 / 99 | 51 / 17 / 5 / 99 |
| **Recall** (unanswerable refused) | **79.4%** (95% 69.1 to 88.2) | **75.0%** (64.7 to 85.3) |
| **False-positive rate** (answerable refused) | **4.8%** (1.0 to 9.6) | **4.8%** (1.0 to 9.6) |
| Precision / F1 | 91.5% / 85.0% | 91.1% / 82.3% |
| Accuracy / MCC | 89.0% / 0.77 | 87.2% / 0.73 |
| On dev (where it was set) | recall 83.8%, false positives 1.9% | recall 80.9%, false positives 1.9% |

- AUROC of the top score as a refusal signal: 0.969 on test (94.6 to 98.8), 0.975 on dev.
- B's 80% target was met on dev (80.9%) and not on test (75.0%).
- The shipped cut-off 0.2557 on this test split: recall 67.6% (46 of 68), false-positive rate 2.9% (3 of 104).
- Dev limit of 1%, 2%, 5% (cut-off 0.567, 0.650, 0.796): test recall 75.0%, 79.4%, 86.8%; test false-positive rate 4.8%, 4.8%, 7.7%. The full test curve is in the results file.
- Recall by pattern at A (10 questions each, 8 for near-miss; descriptive only): abroad 10, later 10, present 9, figures 8, private 8, near-miss 7 of 8, false-premise 2.
- **Spread over 20 more seeds** (median, range): A's cut-off 0.567 (0.241 to 0.796), test recall 79.4% (66.2 to 86.8), false-positive rate 3.8% (0.0 to 10.6); B's cut-off 0.675 (0.529 to 0.810), test recall 82.4% (69.1 to 94.1), false-positive rate 4.8% (1.9 to 6.7). A single split can land anywhere in these ranges; quote the interval and the spread, not one point.
- **The 0.2557 versus 0.49 versus 0.65 gap.** The 2% rule sits on the 3rd lowest of 104 dev scores here, so one split gives 0.650 and the 20 others 0.241 to 0.796. Re-run on the 208 seen questions of the #291 scores it gives about 0.49 (the 5th lowest), not the shipped 0.2557 (the 5th lowest in the older #222 run; the lowest seen scores differ a little between runs). The cut-off moves with the few lowest answerable scores, so it is a noisy choice at this size.

**Sensitivity: reworded answerable questions** (lower word overlap, meaning drift not checked; the 30-pair human check of [pair-check-375.md](../../experiments/abstain/pair-check-375.md) was stopped after the owner marked 3 of the 30 pairs, all "same, rephrased", when the reworded copies stopped being the headline). Cut-off A set on reworded dev scores is 0.157: test recall 64.7% (52.9 to 76.5), false-positive rate 2.9% (0.0 to 6.7); B (0.569): recall 75.0%, false-positive rate 13.5% (7.7 to 20.2); AUROC 0.925 (88.5 to 95.9). The cut-offs of the headline applied to the reworded test questions: A (0.650) refuses 16.3% of them wrongly (17 of 104), B (0.569) 13.5% (14 of 104). A cut-off tuned on questions that share the passage's words wrongly refuses about one in six differently worded questions.

**Limits of this evaluation.**
- No real-user query is in the pool. The answerable questions come from DeepSeek (written with the passage in view) and the unanswerable ones from Claude Sonnet 5.5, reviewed by an Opus subagent (set U was spot-checked by the owner, 21 items); a classifier could separate the classes by writing style rather than by the passage, unmeasured.
- The original wording shares the passage's keywords, which flatters the answerable side; the reworded row is the harsher case; real users are somewhere between, unknown.
- One book, one retrieval stack, scores from one run; test has 68 unanswerable questions (8 to 10 per pattern), so intervals are wide and per-pattern recall is descriptive.
- The shipped 0.2557 was set on the seen questions of all 208 passages, so its figures on this test half are not held-out; A and B are, because each was set on dev alone.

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

# #375: pool and split (seed 375), then the dev/test analysis; needs only the saved scores
uv run python experiments/abstain/build_pool.py
uv run python experiments/abstain/analyse_375.py
```
