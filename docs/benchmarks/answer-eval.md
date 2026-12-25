# Answer-quality eval without a judge model (#221)

A harness that scores the chat endpoint's answers with deterministic metrics, so no judge model or paid API is needed. It unblocks the CI eval job (#22), which was skipped because RAGAS needs a judge; #22 became a deterministic regression gate (see "CI gate").

**Result.** The harness runs in pytest with the fake providers in about 35 s (most of it the Postgres container start). A local run with a real chat model was **not done**: Ollama on this machine held only `bge-m3` (no chat model) on 2026-11-14 and no model was pulled. So no answer-quality number for a real model exists yet.

## Metrics

[evals/answer_eval.py](../../evals/answer_eval.py) posts each question to `POST /books/{id}/chat`, parses the event stream, and scores:

| Metric | Definition |
|---|---|
| Citation hit | A returned citation's chunk contains the question's `evidence` sentence. Same matching as [retrieval_check.py](../../experiments/e2e/retrieval_check.py) (its `norm` is imported): lowercase letters only, no digits, punctuation or Han characters. Questions with no evidence (unanswerable) are not scored. |
| Cited-answer hit | The same, but only chunks the answer cites with a `[n]` marker. Lower than citation hit when the answer cites the wrong passage or none. |
| Token F1, reference recall | Word-token overlap (NFC, lowercase, markers removed, repeats counted) between the answer and the reference `answer`. Only questions that have one. Containment-style recall is the share of reference words found in the answer. |
| Format errors | Status not 200, a malformed event block, first event not `citations`, no single final `done`, unexpected event names, an empty answer, or a transport failure. |
| Stream errors | The stream carried an `error` event (model failed or timed out part-way). Counted separately from format errors. |

**Format check, not a result: citation validity.** Every `[n]` marker in the answer is between 1 and the number of citations. An answer with no marker is valid; it is counted in "answers with no marker" instead. It only catches a marker that points outside the returned passages, not a marker on the wrong passage, and it was 99.5% (95% interval 98.5 to 100, n=197 answers) in the one recorded real-model run ([qwen2.5:3b-instruct](e2e-real-model.md)), so it says little as a headline number and new reports leave it out (#345). It stays in the JSON output (`citation_valid` per question, `citation_valid_pct` in the summary), and the CI gate below still fails when it drops.

Token overlap rewards the right words, not the right meaning, and punishes long answers; treat it as a regression signal, not a quality score. A judge model would add faithfulness, which is not measured here.

## Fake-provider run (plumbing check, not quality)

[test_answer_eval.py](../../apps/api/tests/test_answer_eval.py) seeds the 8-chunk excerpt in [evals/fixtures/mini-book.json](../../evals/fixtures/mini-book.json) (6 blind questions of the checked set plus 1 unanswerable; text is public domain), uses `FakeEmbedder`, and a scripted LLM that answers with the reference plus `[1]`, except one invalid marker `[9]`, one answer with no marker and one mid-stream failure. Retrieval `top_k` is 3. The metrics it produces are therefore set by the script, except the hits, which come from the fake retrieval:

| Metric | Value |
|---|---|
| Questions | 7 |
| Format errors / stream errors | 0 / 1 |
| Citation hit (n=6) | 100.0% |
| Cited-answer hit | 50.0% |
| Citation validity | 85.7% |
| Answers with no marker | 28.6% |
| Token F1, mean (n=6) | 0.8333 |

Citation validity is in this table because the run predates #345; it is a format check, and a new report does not show it.

## Run it

```sh
# Fake providers, in CI and locally (needs Docker for Postgres, like the other chat tests)
uv run pytest apps/api/tests/test_answer_eval.py

# Live: the stack running with a chat model, a book ingested, BOOK_ID its id
BOOK_ID=<uuid> LABEL=ollama uv run python evals/answer_eval.py
```

Environment variables are listed in the script's docstring (`KINDS`, `TOP_K`, `LIMIT`, `OUT_DIR`, ...). A live run writes `evals/results/answer-eval-<label>.json` (summary and per-question rows) and `.md` (summary table). The set's gold chunk numbers belong to the HTML chunking, so evidence-sentence matching is used, as in the e2e note ([e2e-real-model.md](e2e-real-model.md)). The live run reads chunk text from Postgres.

## CI gate (#22)

[.github/workflows/eval.yml](../../.github/workflows/eval.yml) runs on pull requests and pushes to `main` with `contents: read` only. It runs `test_answer_eval.py` with `EVAL_SCORES_OUT` set (the fake providers, Postgres through testcontainers as in `ci.yml`; no secret, no model download, no paid API), then [evals/ci_eval.py](../../evals/ci_eval.py) compares the summary with [evals/baseline.json](../../evals/baseline.json), prints a table (also to the job summary) and exits 1 when a metric is worse than its baseline by more than its tolerance, when a sample size changed, or when a metric is missing. Tolerances: 0 for error counts, 0.5 percentage points for rates, 0.01 for token overlap.

These are **plumbing and regression scores, not model quality**: the scripted answers fix them, so a drop means the harness, retrieval or the chat stream broke. The abstain rate on unanswerable questions is 0% in the baseline because the scripted model never abstains (n=1); it guards the code path only. Sample sizes are stored per metric in the baseline (n=7 questions, 6 with evidence or a reference, 1 unanswerable).

Re-record the baseline on purpose (fixture or script changed) with `EVAL_SCORES_OUT=scores.json uv run pytest apps/api/tests/test_answer_eval.py` then `uv run python evals/ci_eval.py scores.json --record`, and commit the result.

## Left for later

A judge model for faithfulness and relevance (RAGAS context recall, faithfulness and answer correctness need one); a recorded run with a real local chat model; real-model scores in CI.
