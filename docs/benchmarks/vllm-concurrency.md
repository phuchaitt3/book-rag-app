# vLLM (AWQ) against Ollama under concurrent load (#245)

Current result: the fair comparison of 2026-12-14 (#339), on the model the app ships. Its plan was fixed before the run, on 2026-12-01, and changed by dated notes up to 2026-12-14: [plan and notes](vllm-concurrency-history.md#fair-comparison-pre-registration-2026-12-01-339). Earlier runs: [history](vllm-concurrency-history.md).

## Question

With the known confounds controlled, does vLLM serve the app's model size (Qwen2.5-0.5B-Instruct) faster than Ollama at 1, 4 and 16 requests in flight on one T4?

## Results: fair comparison, full run, 2026-12-14 (#339)

**By the pre-registered rule, vLLM is not better: the app stays on Ollama.** In the deciding cell (quantized pair, 16 requests in flight, aggregate output tokens/s, n = 208 requests per run, 3 runs per arm), Ollama produced 98.3 tokens/s (runs 94.4 to 102.7) and vLLM 41.9 (runs 41.4 to 43.9). The gap is 57% of the larger value, against twice the noise (16.8%) and a minimum of 20%. No issue is opened to weigh moving.

**Conditions.** Commit `c8824b1`, kernel `book-rag-fair-serving` version 2, one Kaggle T4 (15 GB) in a manual interactive session, 05:53 to 06:59 UTC. vLLM 0.10.2, torch 2.8.0+cu128, FlashInfer 0.5.3; Ollama 0.40.13. Same 208 prompts as in the [first run](vllm-concurrency-history.md#inputs) (mean 3,014 prompt tokens), sampling as in [note 7](vllm-concurrency-history.md#notes-before-the-full-run). Raw files: `experiments/serving/results/fair-full-*`; the table below comes from `fair_report.py` on those files with the `fair-full-` prefix removed.

**Validity** (n = 208 requests per arm, level and run): 0 failed requests; equal prompt token counts in the two arms of each pair, request by request; at most 205 cached tokens in any request (limit 219); the probe's controls pass in all four arms; vLLM ran V1 with the Triton backend and FlashInfer sampling; Ollama truncated no prompt. No pair or level is invalid.

| Pair, in flight (n = 208 per cell) | Time to first token p50, s: vLLM / Ollama | Decode tokens/s per request, median: vLLM / Ollama | Aggregate output tokens/s: vLLM / Ollama | Verdict on the aggregate |
|---|---|---|---|---|
| quantized, 1 | 0.79 / 0.33 | 49.9 / 148.5 | 28.1 / 72.4 | exploratory: Ollama better |
| quantized, 4 | 0.84 / 0.40 | 15.7 / 29.5 | 49.7 / 85.7 | exploratory: Ollama better |
| **quantized, 16** | 1.56 / 0.68 | 2.96 / 6.44 | **41.9 / 98.3** | **decision: Ollama better** |
| 16-bit, 1 | 0.77 / 0.29 | 62.5 / 100.9 | 33.8 / 59.9 | exploratory: Ollama better |
| 16-bit, 4 | 0.82 / 0.39 | 18.7 / 20.6 | 53.8 / 66.7 | exploratory: no clear difference |
| 16-bit, 16 | 1.51 / 0.58 | 3.29 / 6.48 | 51.6 / 85.4 | exploratory: Ollama better |

Each cell is one run, except the quantized pair at 16 (median of 3 runs for the aggregate, run 1 for the others). Only the bold verdict decides ([note 6](vllm-concurrency-history.md#notes-before-the-full-run)).

- **Time to first token p95** at 16 in flight shows no clear difference in either pair (n = 208).
- **Total latency on matched prompts** was not measured for the quantized pair: 24, 19 and 24 of 208 prompts had matched lengths at 1, 4 and 16, under the 50 required. In the 16-bit pair at 16 in flight (61 matched) there is no clear difference.
- **Peak GPU memory** (whole card): vLLM about 12.5 to 12.7 GiB (its reservation is a setting), Ollama 2.2 GiB quantized and 2.7 GiB 16-bit.

**Against the expectation** (quantized pair unless named):

| Expected | Result |
|---|---|
| At 16 in flight, Ollama's large lead shrinks to no clear difference | Wrong: Ollama better |
| At 1 in flight, vLLM keeps the lower time to first token | Wrong: Ollama lower (0.33 s against 0.79 s, n = 208) |
| At 1 in flight, Ollama keeps the higher decode rate | Right |
| 16-bit pair: vLLM better on aggregate output tokens/s at 16 | Wrong: Ollama ahead (exploratory, n = 208) |

**Looked at after the run (not pre-registered, exploratory).**

- vLLM's aggregate falls from 49.7 tokens/s at 4 in flight to 41.9 at 16 because its answers were shorter at 16, not because it served fewer requests: 208 requests took 222 s at 4 and 176 s at 16 (0.93 and 1.18 requests/s), while mean output fell from 53.2 to 35.5 tokens (n = 208 each). The median answer was about the same (25 tokens), so the difference is in the long answers. Why vLLM's long answers were fewer at 16 was not investigated.
- In requests per second, which does not depend directly on answer length, Ollama is also ahead at 16 in flight: 1.95 to 2.07 against 1.17 to 1.18 (quantized pair, 3 runs, n = 208 each).
- The load is mostly prompt processing: about 3,000 prompt tokens per request against a median answer of 22 to 26 tokens. Hypothesis, not tested: the gap comes mainly from how fast each server processes the prompt on a T4. A workload with long answers could rank them differently.

**Limits**, besides those in "Remaining limits" below: FlashInfer is 0.5.3 with a library path workaround, not the official vLLM image's version ([note 10](vllm-concurrency-history.md#notes-before-the-full-run)); one interactive session on a shared host; both servers ran their settings for this kernel, and no tuning of either was tried; answer quality is not graded.

## Arms

| Pair | vLLM 0.10.2 | Ollama 0.40.13 |
|---|---|---|
| quantized (the primary pair: what each server would ship) | `Qwen/Qwen2.5-0.5B-Instruct-AWQ` (`vllm-awq`) | `qwen2.5:0.5b-instruct`, Q4_K_M, the shipped model (`ollama-q4km`) |
| 16-bit (equal weights) | `Qwen/Qwen2.5-0.5B-Instruct`, `--dtype half` (`vllm-fp16`) | `qwen2.5:0.5b-instruct-fp16` (`ollama-fp16`) |

## Remaining limits

One model size, one GPU class (T4, which gives vLLM neither bf16 nor FlashAttention 2), the quantized pair has two quantization formats and an older AWQ kernel, answer lengths are matched by selection and not forced (the matched prompts lean towards short answers), one round per cell (three runs only for the decision cell, 2026-12-13), the two repetition penalties differ and answers are sampled (note 7), vLLM shares one prefix cache across requests while Ollama caches per slot (note 3), a free shared Kaggle host, memory is set differently (vLLM reserves 85% of the card; Ollama sizes its own), and answer quality is not graded.
<!-- numcheck: ok: a setting, not a measured figure -->

## Reproduce

`python scripts/kaggle_run.py build fair --prompts experiments/serving/data/prompts-208.jsonl`,
then `push fair` and `wait fair` (`fair-smoke`, built with `--limit 8`, is the check before it).
The prompts file is made as described in [Inputs](vllm-concurrency-history.md#inputs). Uses the free weekly Kaggle GPU quota; no paid API.

## Earlier runs

**Qwen2.5 3B, 2026-11-28 (not the model the app ships).** [Full table and limits](vllm-concurrency-history.md#results-qwen25-3b-2026-11-28-not-the-model-the-app-ships). vLLM ran its older V0 engine, and only vLLM applied a repetition penalty ([correction of 2026-12-01](vllm-concurrency-history.md#correction-2026-12-01-two-statements-about-the-245-runs)).

**Result.** Under load vLLM is ahead of Ollama on a few latency figures and on none of the throughput figures by the [rule fixed before the run](vllm-concurrency-history.md#rule-for-calling-a-difference-real). At 16 in flight vLLM's aggregate output rate is 1.15 times Ollama's, not the 2 times expected, and its p95 total latency is not clearly lower. At one request at a time Ollama decodes faster per request (68 against 49 tokens/s). Neither server returned an error in its 624 requests.

**Qwen2.5 0.5B, 2026-11-28: replaced** by the fair comparison above, because the two arms of that run did not decode the same way. [The replaced result](vllm-concurrency-history.md#results-qwen25-05b-2026-11-28-the-model-the-app-ships).
