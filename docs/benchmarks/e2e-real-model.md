# Real-model end-to-end run: a Vietnamese book PDF through the running app (#189)

Until this run, ingestion had only been tested with a fake embedder. This note records one real run on the Compose stack: a PDF uploaded through the API, ingested by the worker with bge-m3 through Ollama, then questioned through the chat endpoint, with the reranker off and on.

**Result.** The PDF ingested (338 pages, 392 chunks, all embedded, 202 s) and a question answered with a streamed reply citing section and page. On the 208 blind questions of the [book test set](../../experiments/book-testset/README.md), the app's own retrieval finds the evidence sentence in the top 5 cited chunks for **75.5%** of questions without the reranker and **88.9%** with it. Hit@1 goes from **47.6% to 80.8%**. The reranker adds about 2.7 s to the median retrieval time (0.14 s to 2.87 s).

The no-reranker figure is well below the in-memory benchmark on the same questions ([book-retrieval.md](book-retrieval.md), arm 4: 89.4% Hit@5). This run does not say why; [retrieval-gap.md](retrieval-gap.md) (#199) does: the app's full-text leg.

## Conditions

| Item | Value |
|---|---|
| Book | Trần Trọng Kim, *Việt Nam sử lược*, Quyển I, Wikisource PDF export (public domain in Vietnam), fetched by [fetch_pdf.py](../../experiments/e2e/fetch_pdf.py) |
| PDF | 338 pages, 6,333,184 bytes, SHA-256 `401a2ac6d3a93a2bca6a6901c2149a1733fa8a77d12c45c1f682ccb067d301aa` (the export is generated, so its bytes can change) |
| Parsed and chunked | 35 sections, 392 chunks (the test set's HTML version of the book: 359 chunks) |
| Machine | Windows 11 laptop, NVIDIA GTX 1660 Ti, 6 GB VRAM, driver 616.92, 16 GB RAM |
| Embedder | `bge-m3` through Ollama 0.40.13 (the worker and the API) |
| Reranker (arm "on") | `BAAI/bge-reranker-v2-m3`, Hugging Face TEI `turing-1.9.4`, fp32, depth 20, `compose.reranker.yaml` |
| Answer model | `qwen2.5:7b-instruct` (used only for the smoke question; the retrieval check stops the stream after the `citations` event, and the API ran with the fake LLM) |
| Code | commit `df0fb2e` (`main` before #191 and #193); the scripts are in this branch |
| Questions | the 208 `blind` questions of `experiments/book-testset/questions.jsonl` (checked set), all scored |
| Date | 2026-11-13 |

## What was measured

[retrieval_check.py](../../experiments/e2e/retrieval_check.py) posts each question to `POST /books/{id}/chat` with `top_k` 6, reads the `citations` event (the ranked chunks the answer would cite), and closes the stream. A hit at rank k means one of the first k cited chunks contains the question's `evidence` sentence. The test set's gold chunk numbers belong to the HTML chunking, so they are not used. Text is compared as lowercase letters only (no spaces, punctuation, digits or Han characters), because the PDF puts page numbers and footnote marks inside sentences and adds the Han spelling after names. Intervals are bootstrap 95% (10,000 resamples, seed 189). A smoke run of 10 questions skipped 3 for those reasons before the matching was loosened; the full run skipped none.

| Arm | Hit@1 | Hit@5 | Median retrieval time | Misses in top 6 |
|---|---|---|---|---|
| Reranker off | 47.6% (40.9–54.3) | 75.5% (69.7–81.2) | 0.136 s | 48 |
| Reranker on | **80.8%** (75.5–86.1) | **88.9%** (84.6–93.3) | 2.865 s | 22 |

Raw per-question ranks: [retrieval-no-rerank.json](../../experiments/e2e/results/retrieval-no-rerank.json) and [retrieval-rerank.json](../../experiments/e2e/results/retrieval-rerank.json). The API log of the reranker run holds no reranker failure or timeout warning, so no question fell back to the fused order.

## What the run showed

- **Ingestion with the real embedder works.** The upload, parsing, chunking and embedding of a real 338-page PDF ran without a code change. The job reached `succeeded` in 202 s on this GPU.
- **A real answer streams with citations.** One question ("Nước Việt ta khởi đầu có sử từ đời nào, vào thế kỷ thứ mấy?") returned "Đời nhà Trần, vào quãng thế kỷ thứ XIII [1]" with six citations (sections and printed pages). Its first token took 133 s because the 7B model was loading with about 1.9 GB of free RAM. That is a cold start and is not a serving figure; the serving note measures warm answers.
- **The reranker is the largest effect in the app too:** +33.2 points Hit@1 and +13.4 points Hit@5 against no reranker, the same direction and order of size as the benchmark's arm 5 (+22 Hit@1 over fusion).

## Open question, answered in #199: why is the app below the benchmark?

The same 208 questions reach 89.4% Hit@5 in the in-memory benchmark (arm 4) and 75.5% here. [retrieval-gap.md](retrieval-gap.md) changes the text, the search and the scoring one at a time: the cause is the app's full-text leg (`ts_rank_cd` over an OR query, no document-frequency weighting). With the benchmark's BM25 in its place the app's fused Hit@5 is 86.5% on this PDF. The PDF's text costs 1 to 3 points (not significant), and the scoring and the embedding side cost nothing.

## Reproduce

The export is regenerated and can fail, so the run's own PDF is also tracked with DVC. With a DVC remote set up, replace the first command below with `dvc pull data/vsl.pdf.dvc` and copy `data/vsl.pdf` to `experiments/e2e/data/`.

```sh
uv run python experiments/e2e/fetch_pdf.py          # writes experiments/e2e/data/vsl.pdf (git-ignored)
pnpm stack:up:rerank                                 # Compose: Postgres, S3, migrate, API, worker, TEI reranker
# upload the PDF (any client that sends a multipart "file"), wait for the ingestion job to succeed
BOOK_ID=<uuid> LABEL=rerank uv run python experiments/e2e/retrieval_check.py
# for the other arm, set the API's reranker provider to none, recreate the api container, and use the label no-rerank
```

Set `CHAT_RATE_LIMIT=0` on the API for the check: it sends 208 questions in a few minutes, and since #193 the default limit is 30 per minute per client. (The reranker-off run above was made before that limit existed.)

## Limits

One book, one machine, one run per arm, no repeats. The questions were written from the HTML chunks of the same book, so the PDF's text and chunk boundaries are new to them. The answer quality was checked on one question only; no figure here measures the generated answers.

## Re-measurement after the BM25 fix, 2026-11-14 (#241)

> **Measured before commit `65030e0`.** The app then ran BM25 with k1 and b read as 1 and 0 (#430), so the figures in this section describe the faulty version. The current ones are in [Re-measurement after the BM25 parameter fix (#436)](#re-measurement-after-the-bm25-parameter-fix-436).

The first run (above) is kept as it was. #204 then replaced the full-text leg with BM25 from stored per-book statistics ([ADR 0011](../adr/0011-bm25-in-postgres-stored-statistics.md)). This section repeats the run on the shipped code to measure the app's own number after the fix.

**Result.** Hit@5 is **86.5%** without the reranker (was 75.5%) and **94.2%** with it (was 88.9%). Hit@1 is **64.9%** (was 47.6%) and **84.1%** (was 80.8%). The no-reranker Hit@5 equals the 86.5% that [retrieval-gap.md](retrieval-gap.md) predicted from the fix alone. The reranker still adds the most at rank 1 (+19.2 points Hit@1, +7.7 Hit@5) and costs about 2.7 s of median retrieval time (0.116 s to 2.827 s).

| Arm | Hit@1 | Hit@5 | MRR@6 | Median retrieval time |
|---|---|---|---|---|
| Reranker off | 64.9% (58.2–71.2) | 86.5% (81.7–90.9) | 74.2% (69.1–79.0) | 0.116 s |
| Reranker on | **84.1%** (78.8–88.9) | **94.2%** (90.9–97.1) | 88.3% (84.4–92.0) | 2.827 s |

Intervals are bootstrap 95% (10,000 resamples of the 208 questions, seed 241). MRR is over the 6 cited chunks (`top_k` 6, the same as the first run, so the paired comparison holds); it is MRR@6, not MRR@10. Pre-fix MRR@6 was 58.2% (52.6–64.0) off and 84.4% (79.7–88.7) on.

**Paired difference against the pre-fix run** (same 208 questions, post-fix minus pre-fix, in points; [retrieval_compare.py](../../experiments/e2e/retrieval_compare.py)):

| Arm | Hit@1 | Hit@5 | MRR@6 |
|---|---|---|---|
| Reranker off | +17.3 (+11.1 to +23.1) | +11.1 (+5.8 to +16.8) | +15.9 (+11.5 to +20.5) |
| Reranker on | +3.4 (+1.0 to +6.2) | +5.3 (+1.9 to +8.7) | +3.9 (+1.5 to +6.7) |

Every interval excludes zero. Post-fix, reranker on minus off: Hit@1 +19.2 (+13.5 to +25.0), Hit@5 +7.7 (+3.8 to +11.5), MRR@6 +14.1 (+10.1 to +18.3). Raw ranks: [retrieval-postfix-no-rerank.json](../../experiments/e2e/results/retrieval-postfix-no-rerank.json) and [retrieval-postfix-rerank.json](../../experiments/e2e/results/retrieval-postfix-rerank.json).

**Conditions that differ from the first run.**

- Code: `main` at commit `e0bb10a` (the first run was at `df0fb2e`).
- PDF: fetched again on 2026-11-14; the export had been regenerated, so the bytes differ (6,331,925 bytes, SHA-256 `e343ad1e6b144e13d6ae1db6ef7438b0e97fc4e06ff7f563bb2a4a404f188167`). It parsed to the same 392 chunks and all 208 questions were scored (none skipped). The ingestion job succeeded in 209 s (the first run: 202 s). The first run's other gap, the PDF's text, was measured as 1 to 3 points in #199.
- One fresh stack and one ingested book served both arms; the API container was recreated with `RERANKER_PROVIDER=none`, then `tei`. `CHAT_RATE_LIMIT=0`. The API log shows no reranker failure or timeout, so no question fell back to the fused order.
- Same machine, embedder (bge-m3 through Ollama), reranker image and depth as the first run. The API used the fake LLM, since the check stops after the `citations` event; the answer model was not run, so this run does not say whether the stack answers end to end after the fix (the optional part of #241 was not done).

**Limits.** One book, one machine, one run per arm, no repeats; the two arms share one ingested book. The two PDF exports differ slightly, so the paired difference mixes the code change with a small change in the text; #199 bounds the text effect at 1 to 3 points. The questions were written from the HTML chunks of the same book.

## Real LLM through the app (#285)

The re-measurement above ran the API with the fake LLM, so it measured retrieval through the chat endpoint and no answer. This section runs the same questions through the same endpoint with the real local answer model.

### Fixed before the run (written 2026-11-16, before any result was seen; not changed afterwards)

- **Questions:** the 208 `blind` questions of `experiments/book-testset/questions.jsonl`, the same 208 as the re-measurement, on the same book (the Wikisource PDF, 392 chunks), all scored; `KINDS=blind`, `TOP_K=6`, one request at a time, no warm-up exclusion (the first question may pay the model load; it is still counted).
- **Arm:** reranker on (depth 20), the arm of the 94.2% figure. One arm only: a second arm would double a run of about 40 minutes of GPU time and the reranker effect is already measured. Answer model `qwen2.5:3b-instruct` (the model of #259; the 7B default does not stay resident beside the reranker on this 6 GB GPU, see [serving-latency.md](serving-latency.md)).
- **Metrics**, from [evals/answer_eval.py](../../evals/answer_eval.py) (#221), no judge model: Hit@1 and Hit@5 from the rank of the evidence sentence among the citations; cited-answer hit; citation validity; token F1 and reference recall against the reference answer; false-abstain rate; format errors; stream errors. 95% intervals: bootstrap, 10,000 resamples, seed 285, over the questions.
- **Consistency rule (retrieval must not change):** the earlier run gave Hit@5 94.2% and Hit@1 84.1%. If the new Hit@5 or Hit@1 differs by more than 2.0 points (4 questions), the section says retrieval changed since that run (code or PDF export) and the answer-level numbers are reported with that caveat. The difference is reported either way.
- **Exit rule:** the run ends when all 208 questions have been sent once. A question that errors is counted as an error, not retried and not dropped. If the model cannot be loaded or the stack cannot be brought up, the run is not made and the section says so. No pass or fail threshold is set on the answer metrics: they are reported with their intervals.
- **Not planned:** a second dataset (the optional part of the issue). It needs another book ingested; it is left to a separate run.

### Status, 2026-11-17: the run was not made

No result exists for this section. The pre-registration above stands unchanged. Four launches failed to produce a result: two waited about 1 hour for the GPU lock and then ran under WSL `bash` (no Docker, no `uv`); the third was stopped by Claude Code when the laptop ran low on memory; the fourth (stack up, PDF ingested in 214 s, 392 chunks) reached the eval, where all 208 requests returned 401 because `evals/answer_eval.py` sent no `X-Dev-User` header (the API now requires it). That run is discarded: it measured nothing about the model. The header is now sent by `answer_eval.py` (`DEV_USER`, default `dev-user`); metrics and the exit rule are unchanged. The fifth launch (ingest done again, 223 s) was stopped by Claude Code for low memory during the eval, before any result was written. Stack and the Ollama process were torn down each time (no volumes created or removed). To finish: run [real_llm_run.sh](../../experiments/e2e/real_llm_run.sh) when the laptop has well over 6 GB free RAM (the other heavy jobs on it have to be idle), then fill in this section.

### Amendment, 2026-11-28: a second arm on the shipped model

Written while the `qwen2.5:3b-instruct` run was in progress, before any of its answer metrics was read and before any `qwen2.5:0.5b-instruct` run of this section.

- **Why:** on 2026-11-28 the app's default answer model became `qwen2.5:0.5b-instruct` (#335), and a number is reported only after a run on the model that ships. The 3B run no longer describes the default.
- **Second arm:** `qwen2.5:0.5b-instruct`, with the questions, book, endpoint, reranker (depth 20), metrics, intervals, consistency rule and exit rule above, unchanged. Only `LLM_MODEL` differs.
- **Which figure answers #285:** the 0.5B arm. The 3B run is reported as it came out and labelled as not the shipped model.
- **Added comparison:** the paired difference 0.5B minus 3B per question (same bootstrap, seed 285) for the cited-answer hit, token F1, reference recall, citation validity, no-marker share and false-abstain rate. No threshold.
- **Code:** the commits between the two arms may change only the default model and the run scripts; the section names both commit ids.

### Owner's decision, 2026-11-28: the 3B run answers #285

Made **after** the 3B result below had been read, so it replaces the amendment's "which figure answers #285" line with knowledge of that result. The 0.5B arm is not run for #285 and #285 closes on the `qwen2.5:3b-instruct` run, the model the 2026-11-16 pre-registration named. This is a one-time exception to the project rule that a task is done only after a run on the shipped model. The figures below still describe a model the app no longer uses by default; the answer quality of `qwen2.5:0.5b-instruct` stays unmeasured (#287).

### Result of the `qwen2.5:3b-instruct` run, 2026-11-28 (not the shipped model)

> **The Hit@k and MRR rows below are not retrieval figures.** They count a refused question as a miss, and the run predates commit `65030e0`. For retrieval, use [the #436 section](#re-measurement-after-the-bm25-parameter-fix-436).

All 208 questions were sent once through the running app with a real answer model. This is the first measurement of the app's answers; it describes the 3B model, which stopped being the default the same day. It does not describe what ships (see the amendment).

| Metric (95% bootstrap interval, seed 285) | Value | Questions |
|---|---|---|
| Hit@1 | 81.2% (75.9–86.5) | 207 |
| Hit@5 | 91.8% (87.9–95.2) | 207 |
| MRR@6 | 85.5% (81.1–89.7) | 207 |
| Cited-answer hit | **47.3%** (40.6–54.1) | 207 |
| Citation validity | 99.5% (98.5–100) | 197 |
| Answers with no `[n]` marker | 22.3% (16.8–27.9) | 197 |
| False-abstain rate | 4.8% (1.9–7.7) | 208 |
| Token F1 against the reference answer, mean | 0.189 (0.161–0.218) | 207 |
| Reference recall, mean | 0.553 (0.492–0.614) | 207 |

Errors, counted and not retried: 3 stream errors (the first question, 34 s, while the model loaded; two later ones after about 184 s) and 1 question answered HTTP 503 because retrieval passed its timeout (it is the one left out of the 207). 22 answers that carried a marker are 6 characters or shorter, such as `[1]` alone. Total time per question: median 15.2 s, 95th percentile 18.6 s (one request at a time).

**Consistency rule: retrieval changed since the earlier run.** Hit@5 is 2.4 points below the 94.2% figure and Hit@1 2.9 below 84.1%, both past the 2.0-point limit, so the answer figures carry that caveat. Per question against [retrieval-postfix-rerank.json](../../experiments/e2e/results/retrieval-postfix-rerank.json): 6 questions that ranked first then now abstain and return no citations, so they score as misses; 1 question moved from not found to rank 3; 1 was the 503. The other 200 have the same rank. The PDF is byte-identical (same SHA-256). So the drop comes from abstentions and one timeout, not from a different ranking. All 10 abstentions of this run returned no citations.

**Conditions.** Code at commit `3522996`; PDF SHA-256 `e343ad1e…`, 392 chunks, ingested in 285 s. Laptop GTX 1660 Ti (6 GB), GPU clock capped at 1350 MHz, CPU turbo off, WSL VM capped at 4 GB; Ollama 0.40.13 serving `qwen2.5:3b-instruct` (Q4_K_M, context 4,096) and `bge-m3`; reranker as above, with no reranker warning in the API log. Peak GPU temperature 63 °C, no thermal slowdown. Of the Ollama log's requests, 794 ended `truncated = 0` and 3 ended `truncated = 1`. Other chats were using the machine, and free memory fell under 1 GB during the run, so the timings are not clean latency figures.

Raw results: [answers](../../experiments/e2e/results/answer-eval-qwen3b-rerank-on.json) and [intervals](../../experiments/e2e/results/answer-eval-qwen3b-rerank-on.ci.json).

**Limits.** One book, one machine, one run. No judge model: token F1 and reference recall measure word overlap, and the cited-answer hit checks the cited chunk against the evidence sentence, so none of them says the answer is correct. The questions were written from the HTML chunks of the same book.

## Re-measurement after the BM25 parameter fix (#436)

**Why.** The app ran BM25 with k1 and b read as 1 and 0 until commit `65030e0` (#430), so the 86.5% and 94.2% above, and the refusal scores behind the 0.6929 cut-off, were measured on the faulty version.

### Fixed before the run (written 2026-12-22, before any result was seen)

- **Stack:** `main` with refusal off ([refusal_off.yaml](../../experiments/e2e/refusal_off.yaml)), the saved PDF (SHA-256 `e343ad1e…`, 392 chunks expected), laptop with the GPU clock capped.
- **Runs:** [retrieval_check.py](../../experiments/e2e/retrieval_check.py) on the 208 reworded questions, reranker off and on; [abstain_scores.py](../../experiments/e2e/abstain_scores.py) with the reranker on, on the question files of #291.
- **Search:** report Hit@1, Hit@5, MRR@6 per arm and the paired difference from the #241 files. No pass or fail line; the new figures replace the old as current whatever they are. A run counts only if all 208 questions are scored and the API log shows no reranker fallback.
- **Refusals:** [fixed_cut_436.py](../../experiments/abstain/fixed_cut_436.py) applies the cut-off 0.6929 to the #375 test half (split unchanged). The cut-off is not re-tuned on these scores. Refusal figures are reported separately from search figures.

### Result, 2026-12-22

**With the reranker, Hit@5 is 94.7%; without it, 89.9%. These replace 94.2% and 86.5% as the current figures.** With the reranker, one more question of 208 is a top-5 hit. Without it Hit@5 rose by 3.4 points and Hit@1 fell by 2.4; both intervals reach zero, so neither change is established.

| Arm (208 questions) | Hit@1 | Hit@5 | MRR@6 | Median retrieval time |
|---|---|---|---|---|
| Reranker off | 62.5% (55.8–68.8) | 89.9% (85.6–93.8) | 73.8% | 0.217 s |
| Reranker on | **84.1%** (78.8–88.9) | **94.7%** (91.3–97.6) | 88.5% | 3.195 s |

Paired difference against the #241 files, same questions, new minus old, in points (bootstrap 95%):

| Arm | Hit@1 | Hit@5 | Hit@5 questions gained / lost |
|---|---|---|---|
| Reranker off | -2.4 (-7.2 to +2.4) | +3.4 (0.0 to +6.7) | 10 / 3 |
| Reranker on | 0.0 (0.0 to 0.0) | +0.5 (0.0 to +1.4) | 1 / 0 |

**Refusals at the unchanged cut-off 0.6929** (test half of #375, Wilson 95%): 55 of 68 unanswerable questions refused (80.9%, 70.0 to 88.5), 5 of 104 answerable ones wrongly refused (4.8%, 2.1 to 10.8), 17 of 104 when reworded (16.3%). All three counts equal the ones published before the fix. Over the whole unanswerable set, 113 of 136 are refused.

**Validity.** All 208 questions were scored in both arms, the PDF gave the expected 392 chunks, and there was no reranker fallback. The GPU clock was capped at 1350 MHz and CPU turbo was off, so do not compare the times with those of #241. Files: [reranker on](../../experiments/e2e/results/retrieval-436-rerank.json), [reranker off](../../experiments/e2e/results/retrieval-436-no-rerank.json), [refusal scores](../../experiments/e2e/results/abstain-scores-436-rerank.json).

**The answer-model run (#285) was not repeated.** Its Hit@5 of 91.8% mixes two things: whether search found the passage, and whether the app chose to answer. Six questions whose passage ranked first were refused and counted as misses. The scoring script now reports no Hit@k or MRR for a run that refused any question with evidence, so search is measured with refusal off, as here. The 3B run was not repeated, and the 0.5B model has no run yet (#287).

**Limits.** One book, one machine, one run per arm; questions written by a model from the HTML chunks of the same book.

## Re-measurement with the pg_textsearch keyword search (#461)

**Why.** [ADR 0012](../adr/0012-bm25-design-comparison.md) replaces the keyword search. Its ranking uses word statistics of the whole library instead of one book's, and the refusal score is computed on the fused list, which contains keyword results. So both figures of #436 have to be measured again.

### Fixed before the run (written 2026-12-23, before any result was seen)

- **Stack:** branch `feat/461-pg-textsearch` with refusal off ([refusal_off.yaml](../../experiments/e2e/refusal_off.yaml)), the PDF of #436 (SHA-256 `e343ad1e…`, 392 chunks expected), laptop with the GPU clock capped at 1500 MHz. The database is new and holds only this book, because other books would change the word statistics. Script: [run_461.sh](../../experiments/e2e/run_461.sh).
- **Index state:** an upload writes each chunk twice (text, then vector), so the index may count old copies until Postgres cleans up. Automatic cleanup is off for the table during the upload; [index_state.py](../../experiments/e2e/index_state.py) saves the keyword top 30 of the 208 reworded questions before and after a `VACUUM`. Reported: how many questions change their top 5 and top 30. All other runs use the cleaned state.
- **Search:** [retrieval_check.py](../../experiments/e2e/retrieval_check.py) on the 208 reworded questions, reranker off and on. Reported: Hit@1, Hit@5, MRR@6, and the paired difference from the #436 files. The baselines are Hit@5 89.9% (off) and 94.7% (on).
- **Stop line:** if Hit@5 without the reranker is below 88.9% (more than 1 point under the baseline), the work stops and the owner decides.
- **Refusals:** [abstain_scores.py](../../experiments/e2e/abstain_scores.py) with the reranker on, on the 632 questions of #436; [fixed_cut_436.py](../../experiments/abstain/fixed_cut_436.py) applies the unchanged cut-off 0.6929 to the same test half. No pass or fail line, and the cut-off is not re-tuned. Baselines: 55 of 68 refused, 5 of 104 wrongly refused, 17 of 104 when reworded.
- **HTML version of the book:** `quality.py --app` runs the old search and the app's own searcher on the same chunks, each fused with the same vector ranking. The baseline is Hit@5 89.9%. This route does not go through the running app.
- **Speed:** at 20,000 synthetic chunks, the index build time, and the keyword search time for a user with few chunks. If the 95th percentile is over 150 ms for several books, the app searches each book separately and merges the results.
- **Valid only if** all questions are scored and the API log shows no reranker fallback.

### Result

**Index state after an upload (2026-12-23):** the ranking does not depend on the cleanup in any way that matters. Before the `VACUUM` the table held 392 old copies of its 392 chunks. No question changed its top 5; 4 of 208 changed the order of their top 30, and 1 changed a member of it.

**Search and refusals (2026-12-23).** Hit@5 is 89.4% without the reranker and 94.7% with it: within 1 point of the baseline, so the stop line was not reached. Same 208 reworded questions, bootstrap 95%.

| Arm | Hit@1 | Hit@5 | MRR@6 | Median retrieval time | Hit@5 against #436 |
|---|---|---|---|---|---|
| Reranker off | 63.0% (56.2–69.7) | **89.4%** (85.1–93.3) | 74.0% | 0.167 s | -0.5 points (-2.4 to +1.0) |
| Reranker on | 84.1% (78.8–88.9) | **94.7%** (91.3–97.6) | 88.5% | 2.979 s | 0.0 points (0.0 to 0.0) |

Refusals at 0.6929 are the same three counts as before: 55 of 68 unanswerable refused (80.9%, Wilson 70.0 to 88.5), 5 of 104 answerable wrongly refused (4.8%, 2.1 to 10.8), 17 of 104 when reworded (16.3%). All questions were scored and the API log shows no reranker fallback. Files: [reranker off](../../experiments/e2e/results/retrieval-461-no-rerank.json), [reranker on](../../experiments/e2e/results/retrieval-461-rerank.json), [refusal scores](../../experiments/e2e/results/abstain-scores-461-rerank.json). Refusals without the reranker were not measured again ([abstain.md](abstain.md), "Current default").

**HTML version of the book.** Old search 89.9%, new 90.4% (+0.5 points, 0.0 to +1.4; one question gained, none lost). On the PDF chunks this route gives the same 89.9% and 89.4% as above. With 24 other books in the library the new search gives 89.9% (PDF) and 90.4% (HTML). File: [quality-app.json](../../experiments/bm25-options/quality-app.json). It was run again after the fix below, with identical numbers.

**Speed, and a fault it found.** The first form of the search checked the book's owner with a join to `books`. Where one owner has few of many books, Postgres then read that owner's chunks and scored them one by one outside the ranking index, about 1 ms a chunk: a median of 782 ms for a user with 750 chunks among 2,470 (and 1,026 ms for one such search at 20,845 chunks, against 19 ms with the fix). The owned books are now passed as an array, so every chunk is scored inside the index; `test_repeated_searches_keep_using_the_index` fails on the old statement. The search results above were measured with the old statement; on one book both statements gave identical quality figures.

After the fix, [small_user.py](../../experiments/bm25-options/small_user.py) at 20,845 chunks (laptop, CPU up to 100%, Postgres default settings, Docker Desktop with 4 GB; 208 questions, one search at a time):

| Searching | Chunks searched | p50 | p95 | Chunks returned (median) |
|---|---|---|---|---|
| 1 book | 5 | 7 ms | 8 ms | 5 |
| 3 books | 15 | 67 ms | 91 ms | 15 |
| 10 books | 50 | 61 ms | 79 ms | 30 |
| 2 books | 150 | 34 ms | 68 ms | 30 |
| 2 books | 750 | 17 ms | 25 ms | 30 |
| 1 book | 75 | 8 ms | 10 ms | 30 |
| 1 book | 375 | 13 ms | 17 ms | 30 |
| 1 book of 375 (library user) | 375 | 13 ms | 17 ms | 30 |
| 10 books of 375 (library user) | 3,750 | 13 ms | 17 ms | 30 |

In no search did a matching chunk go missing: whenever at least 30 chunks of the books matched, 30 came back. Every several-book p95 is under the 150 ms line, so books are not searched one by one. Several books that hold very few chunks are the slowest case, because the index is read past other chunks until 30 of theirs are found or no match is left; this will grow with the library. Building the index took 38, 31 and 30 s (122 MB); uploads wait while migration 0009 builds it. Not measured: concurrent searches, and libraries over 21,000 chunks on this code.

