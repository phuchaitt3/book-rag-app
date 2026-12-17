# vLLM (AWQ) against Ollama under concurrent load (#245)

Status: **pre-registered 2026-11-19, before any run.** Results are added in a later section; the
sections above it are not edited after the first run (a change is a dated note below it, and the
numbers it touches are then exploratory).

## Question

The single-request benchmark ([serving-latency.md](serving-latency.md)) cannot show what a
continuous-batching server does. Does vLLM serving an AWQ-quantized Qwen2.5-3B-Instruct keep
latency and throughput better than Ollama serving the same model family at 4 and 16 requests in
flight, on the same GPU?

## Arms

Both on one Kaggle T4 (15 GB, Turing), driven by the same client script and prompts:

| Arm | Server | Weights |
|---|---|---|
| vllm-awq | vLLM 0.10.2 (pinned), `--dtype half --quantization awq --max-model-len 8192 --gpu-memory-utilization 0.85 --max-num-seqs 16`, XFORMERS attention | `Qwen/Qwen2.5-3B-Instruct-AWQ` (4-bit AWQ, from Hugging Face) |
| ollama-q4km | Ollama (version recorded by the run), `OLLAMA_NUM_PARALLEL=16`, `OLLAMA_CONTEXT_LENGTH=8192` | `qwen2.5:3b-instruct` (Q4_K_M GGUF, from the Ollama registry) |

The two are the same model family at nominally the same bit width but **not identical weights**
(AWQ against Q4_K_M); the comparison is of two serving stacks as people would deploy them, not of
one set of weights on two engines. Ollama gets `NUM_PARALLEL=16` so it is not held to its default
single or four slots; that setting is part of the arm.

## Inputs

The 208 questions of `experiments/serving/questions-208.json`. Each prompt is the exact chat
request the app builds (system prompt, six retrieved and reranked passages, question), captured by
pointing the running app at a stub server (`capture_stub.py`, `dump_prompts.py`), so the Kaggle
job needs no database. The prompts file stays out of git (`experiments/serving/data/`, git-ignored);
its sha256 goes in the results section. `max_tokens` 256, temperature 0, same for both arms.

## Procedure

`concurrency_bench.py` sends all 208 prompts at each concurrency C in {1, 4, 16} (a pool of C
workers; a worker sends its next prompt as soon as its previous answer ends), after 4 uncounted
warm-up requests. Each level runs **once** per arm. Request-level statistics use the 208 requests
of a level; the arms are not repeated, so run-to-run variation (other tenants on the host, GPU
clocks) is not measured and is named as a limit.

## Metrics (fixed in advance)

Per level and arm: time to first token (p50, p95), total latency (p50, p95), decode tokens/s per
request (median), aggregate output tokens/s (all tokens over wall time), error count, peak GPU
memory from `nvidia-smi` (whole card, so vLLM's up-front KV-cache reservation shows as peak).
Intervals: 95% percentile bootstrap, 2,000 resamples, seed 259, over the requests of a level.

## Rule for calling a difference real

Per metric and level, the arms differ when **the 95% intervals do not overlap and the point
estimates differ by at least 20%**. Aggregate tokens/s has no interval (one run per level), so a
difference there is reported as a ratio and called real only when the ratio is at least 1.5 and the
request-level metrics at that level agree in direction. Everything else is reported as "no clear
difference". A null or mixed result is a valid finish. Peak memory is descriptive only.
<!-- numcheck: ok: thresholds of a decision rule fixed before the run, not measured figures -->

## Expectation (stated before the run, so it can be wrong)

At C=1 the arms are close (within 20%); at C=16 vLLM's aggregate tokens/s is at least 2x Ollama's
and its p95 total latency lower.
<!-- numcheck: ok: an expectation stated before the run, not a measured figure -->

## What the numbers cannot show

One model size (3B), one GPU class (T4), two stacks with different quantization formats, a single
run per level, prompts with real retrieval context but answers cut at 256 tokens, no answer-quality
comparison (AWQ and Q4_K_M answers are not graded here), a free shared Kaggle host. They do not say
anything about larger models, Ampere or newer GPUs, or the 6 GB laptop GPU, which cannot hold vLLM
next to the embedder and reranker.

## Reproduce

`python scripts/kaggle_run.py build serving --prompts experiments/serving/data/prompts-208.jsonl`,
then `push`, `wait`. Uses the free weekly Kaggle GPU quota; no paid API.

## Notes after pre-registration

- **2026-11-27, before any run:** since the pre-registration the app refuses a question whose best
  passage scores under 0.2557 and calls no model (#222). To keep 208 prompts, the dump runs with
  both abstain thresholds at -1. Each prompt is still the one the app builds from the retrieved
  passages; the dump records each question's top score, so the number the shipped app would have
  refused is reported with the results.
- **2026-11-27, smoke kernel (8 prompts, not a result):** the Ollama arm answered every request;
  vLLM did not start because transformers 5 was installed. The kernel now pins transformers below
  5. The Ollama arm runs v0.40.13 from a checksummed release instead of the install script. The
  smoke has not been repeated since the pin.

## Results: Qwen2.5 3B, 2026-11-28 (not the model the app ships)

**Result.** Under load vLLM is ahead of Ollama on a few latency figures and on none of the throughput figures by the rule above. At 16 in flight vLLM's aggregate output rate is 1.15 times Ollama's, not the 2 times expected, and its p95 total latency is not clearly lower. At one request at a time Ollama decodes faster per request (68 against 49 tokens/s). Neither server returned an error in its 624 requests.

| In flight | Metric (95% interval) | vLLM, AWQ | Ollama, Q4_K_M | Verdict by the rule |
|---|---|---|---|---|
| 1 | Time to first token p50, s | 1.14 (1.11–1.16) | 1.37 (1.33–1.38) | no clear difference (borderline, see below) |
| 1 | Time to first token p95, s | 1.32 (1.30–1.38) | 1.55 (1.51–1.57) | no clear difference |
| 1 | Total latency p50, s | 1.80 (1.76–1.90) | 1.84 (1.78–1.98) | no clear difference |
| 1 | Total latency p95, s | 4.00 (3.18–5.90) | 3.68 (3.09–5.05) | no clear difference |
| 1 | Decode tokens/s per request, median | 49.27 (49.21–49.37) | 68.26 (68.21–68.34) | Ollama better |
| 1 | Aggregate output tokens/s | 23.4 | 25.2 | ratio 0.93: no clear difference |
| 1 | Errors (of 208) | 0 | 0 | |
| 1 | Output tokens, all requests | 10474 | 10984 | |
| 1 | Peak GPU memory, MiB (descriptive) | 13583 | 6957 | |
| 4 | Time to first token p50, s | 1.17 (1.16–1.19) | 1.50 (1.49–1.52) | vLLM better |
| 4 | Time to first token p95, s | 2.45 (2.30–2.57) | 2.97 (2.83–3.19) | no clear difference (borderline, see below) |
| 4 | Total latency p50, s | 4.37 (4.02–4.74) | 6.03 (5.39–6.73) | vLLM better |
| 4 | Total latency p95, s | 13.99 (12.47–20.04) | 23.41 (18.44–29.48) | no clear difference |
| 4 | Decode tokens/s per request, median | 10.94 (10.47–11.87) | 8.79 (8.09–9.54) | no clear difference (borderline, see below) |
| 4 | Aggregate output tokens/s | 34.0 | 26.7 | ratio 1.27: no clear difference |
| 4 | Errors (of 208) | 0 | 0 | |
| 4 | Output tokens, all requests | 10474 | 11396 | |
| 4 | Peak GPU memory, MiB (descriptive) | 14125 | 6959 | |
| 16 | Time to first token p50, s | 1.37 (1.25–2.06) | 2.33 (2.25–2.67) | vLLM better |
| 16 | Time to first token p95, s | 7.56 (3.75–14.63) | 9.31 (5.75–15.78) | no clear difference |
| 16 | Total latency p50, s | 14.97 (13.57–16.63) | 17.51 (15.93–19.85) | no clear difference |
| 16 | Total latency p95, s | 50.96 (45.58–69.75) | 65.93 (54.35–83.54) | no clear difference |
| 16 | Decode tokens/s per request, median | 2.59 (2.46–2.68) | 2.36 (2.27–2.43) | no clear difference |
| 16 | Aggregate output tokens/s | 38.2 | 33.1 | ratio 1.15: no clear difference |
| 16 | Errors (of 208) | 0 | 0 | |
| 16 | Output tokens, all requests | 10463 | 10771 | |
| 16 | Peak GPU memory, MiB (descriptive) | 14125 | 6961 | |

"Ratio" on the aggregate rows is vLLM divided by Ollama.

**The expectation was wrong.** At one in flight the latency figures are within 20% as expected, but decode speed is not. At 16 in flight vLLM's aggregate rate did not reach 2 times Ollama's.

**Borderline cells.** The rule says "differ by at least 20%" and did not fix which value is the base. Three cells pass against the lower value and fail against the higher one; they are reported as no clear difference: time to first token p50 at 1 in flight (1.14 against 1.37 s), time to first token p95 at 4 (2.45 against 2.97 s), and decode tokens/s at 4 (10.9 against 8.8).

**Conditions.** Kaggle T4 (15 GB, `CUDA_VISIBLE_DEVICES=0`), one kernel running the vLLM arm and then the Ollama arm; repository commit `e95a0db`; vLLM 0.10.2 with torch 2.8.0+cu128; Ollama 0.40.13, which reported 16 slots of 8,192 tokens and truncated no prompt. Prompts file sha256 `fe229f2ef7fe39a70e973dfd470c2620179f4b4e1106fa94394b909414a5c0f0`; abstaining was off for the dump, and the shipped threshold would refuse 10 of these 208 questions.

Raw data in [experiments/serving/results/](../../experiments/serving/results/): `concurrency-vllm-awq*`, `concurrency-ollama-q4km*`, `concurrency-env.txt`.

**Limits found by the run, besides those above.**

- **vLLM ran its older V0 engine.** The kernel sets `VLLM_ATTENTION_BACKEND=XFORMERS` for the Turing card, and vLLM 0.10.2 does not support that in its V1 engine, so it fell back to V0. These figures do not describe the V1 engine or a newer GPU.
- The same 208 prompts were sent at each level, after 4 warm-up prompts taken from them, and neither server's prompt caching was controlled.
- The servers did not produce the same amount of text (10,463 to 11,396 output tokens per level), as their weights differ.
- Peak memory is the whole card: vLLM reserves its key-value cache up front (`--gpu-memory-utilization 0.85`), so it is not what vLLM needs.

## Amendment, 2026-11-28: the same comparison on the shipped model size

Written after the 3B results above and before any 0.5B run.

- **Why:** on 2026-11-28 the app's default answer model became `qwen2.5:0.5b-instruct`, and a number is reported for the model that ships. The 3B comparison no longer describes it.
- **Change:** only the weights. vLLM serves `Qwen/Qwen2.5-0.5B-Instruct-AWQ`, Ollama serves `qwen2.5:0.5b-instruct`. Prompts file, server flags, levels, metrics, intervals, the rule for a real difference (including the reading of "20%" as against the higher value too) and every limit stay as above.
- **Expectation, so it can be wrong:** the smaller model leaves more of the card for the key-value cache and spends less time per token, so the gaps at 16 in flight stay about the same size or shrink; vLLM's aggregate rate stays under 2 times Ollama's.
- **Which figures answer #245:** both, each labelled with its model.

## Results: Qwen2.5 0.5B, 2026-11-28 (the model the app ships)

**Result.** With the 0.5B model the lead reverses with load. At 16 requests in flight Ollama's aggregate output rate is 1.63 times vLLM's (255.1 against 156.5 tokens/s), and it is better on three of the four latency figures and on decode speed. At one request at a time vLLM sends the first token sooner and Ollama decodes faster per request. No request failed in either arm (624 requests each).

| In flight | Metric (95% interval; n = 208 requests per level) | vLLM, AWQ | Ollama, Q4_K_M | Verdict by the rule |
|---|---|---|---|---|
| 1 | Time to first token p50, s | 0.19 (0.19–0.19) | 0.32 (0.32–0.32) | vLLM better |
| 1 | Time to first token p95, s | 0.23 (0.22–0.24) | 0.36 (0.35–0.36) | vLLM better |
| 1 | Total latency p50, s | 0.35 (0.34–0.36) | 0.41 (0.39–0.42) | no clear difference |
| 1 | Total latency p95, s | 1.07 (0.62–1.75) | 0.84 (0.65–1.35) | no clear difference |
| 1 | Decode tokens/s per request, median | 144.72 (143.25–145.61) | 205.81 (203.31–207.37) | Ollama better |
| 1 | Aggregate output tokens/s | 85.2 | 69.9 | ratio 1.22: no clear difference |
| 1 | Errors (of 208) | 0 | 0 | |
| 1 | Output tokens, all requests | 7549 | 6654 | |
| 1 | Peak GPU memory, MiB (descriptive) | 13555 | 2225 | |
| 4 | Time to first token p50, s | 0.23 (0.22–0.24) | 0.14 (0.13–0.16) | Ollama better |
| 4 | Time to first token p95, s | 0.53 (0.43–0.58) | 0.25 (0.23–0.28) | Ollama better |
| 4 | Total latency p50, s | 0.78 (0.73–0.87) | 0.51 (0.45–0.57) | Ollama better |
| 4 | Total latency p95, s | 3.10 (1.97–4.40) | 3.03 (1.53–5.37) | no clear difference |
| 4 | Decode tokens/s per request, median | 45.28 (42.01–51.03) | 53.63 (52.39–54.40) | no clear difference |
| 4 | Aggregate output tokens/s | 135.9 | 164.1 | ratio 0.83: no clear difference |
| 4 | Errors (of 208) | 0 | 0 | |
| 4 | Output tokens, all requests | 7551 | 7130 | |
| 4 | Peak GPU memory, MiB (descriptive) | 13679 | 2229 | |
| 16 | Time to first token p50, s | 0.42 (0.39–0.43) | 0.21 (0.20–0.23) | Ollama better |
| 16 | Time to first token p95, s | 1.31 (0.89–2.47) | 0.68 (0.48–0.69) | Ollama better |
| 16 | Total latency p50, s | 2.51 (2.33–2.69) | 1.10 (0.96–1.30) | Ollama better |
| 16 | Total latency p95, s | 10.33 (6.94–14.82) | 6.98 (3.93–9.13) | no clear difference |
| 16 | Decode tokens/s per request, median | 11.17 (10.79–11.55) | 19.47 (18.45–20.54) | Ollama better |
| 16 | Aggregate output tokens/s | 156.5 | 255.1 | ratio 0.61: Ollama better |
| 16 | Errors (of 208) | 0 | 0 | |
| 16 | Output tokens, all requests | 7502 | 6499 | |
| 16 | Peak GPU memory, MiB (descriptive) | 13805 | 2229 | |

"Ratio" on the aggregate rows is vLLM divided by Ollama.

**The expectation was wrong** (n = 208 per level). It said the gaps at 16 in flight would stay about the same or shrink. vLLM's aggregate rate did stay under 2 times Ollama's, but the order reversed: with 3B it was 1.15 times Ollama's, with 0.5B it is 0.61 times.

**No borderline cell** in this run (n = 208 per level): no verdict depends on which value the 20% is taken against.

**Conditions.** As for the 3B run: Kaggle T4 (15 GB), one kernel (`serving-05b`) running the vLLM arm and then the Ollama arm; repository commit `42d60a7`; vLLM 0.10.2 with torch 2.8.0+cu128 and `Qwen/Qwen2.5-0.5B-Instruct-AWQ`; Ollama 0.40.13 with `qwen2.5:0.5b-instruct`, 16 slots of 8,192 tokens, no prompt truncated (n = 628 requests including warm-up). Same prompts file (sha256 above). Reproduce with `python scripts/kaggle_run.py build serving-05b --prompts experiments/serving/data/prompts-208.jsonl`, then `push serving-05b` and `wait serving-05b`.

Raw data in [experiments/serving/results/](../../experiments/serving/results/): `concurrency-05b-*`.

**Limits found by the run, besides those of the 3B section** (which hold here too, including vLLM's V0 engine).

- One run per level, so the aggregate ratios have no interval.
- The servers produced different amounts of text (6,499 to 7,551 output tokens per level over n = 208 requests; vLLM produced more at every level), so total latency compares answers of different lengths.
- The cause of the reversal was not investigated. These figures do not show that Ollama is the faster server for small models in general.
- Answer quality of neither 0.5B arm is graded here (#287).

## What this means for the app

The app ships `qwen2.5:0.5b-instruct` on Ollama. On this evidence (n = 208 questions per level, one T4) there is no throughput reason to move it to vLLM: vLLM did not do better under load, and it reserved about 13.8 GiB of the card against Ollama's 2.2 GiB (its reservation is a setting, not a need).

## Correction, 2026-12-01: two statements about the #245 runs

Added for #339; the figures above are unchanged.

- **V0 engine.** The limit "The kernel sets `VLLM_ATTENTION_BACKEND=XFORMERS` for the Turing card" names the wrong cause. What put vLLM on its V0 engine was the backend name the kernel chose: `XFORMERS` is not a V1 backend name. The card did not require it (read from the vLLM 0.10.2 source; the smoke run below tests it on a T4).
- **A confound the runs did not list: repetition penalty.** Both model repositories on Hugging Face ship `repetition_penalty` 1.1 in `generation_config.json`, which vLLM applies unless told not to. Ollama 0.40.13 defaults to 1.0. So in the #245 runs the two arms did not decode the same way, which may explain part of the difference in output length.

## Fair comparison: pre-registration, 2026-12-01 (#339)

Written before any run of the `fair` kernel. A change after the first full-run result is a dated note and makes the figures it touches exploratory. Changes forced by the smoke runs, before any full run, are dated notes too.

### Question

With the known confounds controlled, does vLLM serve the app's model size (Qwen2.5-0.5B-Instruct) faster than Ollama at 1, 4 and 16 requests in flight on one T4?

### Arms

| Pair | vLLM 0.10.2 | Ollama 0.40.13 |
|---|---|---|
| quantized (the primary pair: what each server would ship) | `Qwen/Qwen2.5-0.5B-Instruct-AWQ` (`vllm-awq`) | `qwen2.5:0.5b-instruct`, Q4_K_M, the shipped model (`ollama-q4km`) |
| 16-bit (equal weights) | `Qwen/Qwen2.5-0.5B-Instruct`, `--dtype half` (`vllm-fp16`) | `qwen2.5:0.5b-instruct-fp16` (`ollama-fp16`) |

### Made equal

| Confound | Control | How it is checked |
|---|---|---|
| 1. Prompt caching (replaced 2026-12-13, note 3) | every request, warm-ups included, starts with its own line (16 hex characters from round, level and prompt index), the same line in all arms | cached prompt tokens, as each server reports them per request; a probe that sends one prompt twice without the line, as a positive control |
| 2. vLLM engine | `VLLM_ATTENTION_BACKEND` unset, so vLLM keeps V1 | server log |
| 3. AWQ kernel on a T4 | not controllable for `vllm-awq`; absent from the 16-bit pair | server log |
| 4. Unequal weights | not controllable for the quantized pair; the 16-bit pair uses the same published weights, converted by each project | model files and revisions recorded |
| 5. Unequal output lengths | Ollama's API cannot ignore the end-of-answer token, so lengths are not forced: total latency is judged only on prompts both arms answered with lengths within 10% (of the longer), per round; the other metrics are rates or first-token times | matched count reported per round; fewer than 50 matched means "not measured" |
| 6. Repetition penalty | vLLM runs with `--generation-config vllm`, so no penalty in either server | flags recorded in the summary files |
| Input (sampling restated 2026-12-13, note 1) | same 208 prompts, same client, `max_tokens` 256, temperature 0 | prompt token count equal per request between the two arms of a pair |
| Concurrency and context | 16 slots (`--max-num-seqs 16`, `OLLAMA_NUM_PARALLEL=16`), 8,192 tokens | server log |
<!-- numcheck: ok: settings and thresholds fixed before the run, not measured figures -->

### Procedure

One kernel on one T4, one server running at a time, the card emptied between servers. Smoke first (`fair-smoke`: 8 prompts, 4 in flight, one round, plus the cache probe), until the checks above pass. Then the full run (`fair`): three rounds of all four arms at 1, 4 and 16 in flight, 208 prompts per level, arm order reversed in the second round, the server restarted for each arm and round, 4 uncounted warm-up requests. **Replaced 2026-12-13 (notes 2 and 4):** one round of all four arms plus two restarted reruns of the decision cell; C uncounted warm-up requests before each level.
<!-- numcheck: ok: the planned design, not measured figures -->

### Metrics

Per pair and level: time to first token (p50, p95), total latency on matched prompts (p50, p95), decode tokens/s per request (median), aggregate output tokens/s, each computed per round. Descriptive only: total latency on all prompts, output tokens, peak GPU memory (whole card).

### Rule

**Replaced 2026-12-13 (notes 3 and 4); the original text follows for the record.**

- A metric differs when all three rounds of one arm lie beyond all three of the other **and** the medians differ by at least 20% of the larger one. Otherwise: no clear difference. `experiments/serving/fair_report.py` applies the rule.
- A pair and level is **invalid** (no verdict) if any request fails, if either arm takes more than 2% of its prompt tokens from cache, or if the two arms did not receive the same prompt token counts.
- The whole run does not count if the vLLM log shows the V0 engine.
- **What the result changes:** the app stays on Ollama unless, in the quantized pair at 16 in flight, vLLM is better on aggregate output tokens/s. If it is, an issue is opened to weigh moving (answer quality and memory still unmeasured here); this run alone does not move the app.
<!-- numcheck: ok: thresholds of a decision rule fixed before the run, not measured figures -->

### Expectation, so it can be wrong

- Quantized pair: Ollama's large lead at 16 in flight (the #245 run) shrinks to "no clear difference" on aggregate output tokens/s; vLLM keeps the lower time to first token at 1 in flight, and Ollama the higher decode rate there.
- 16-bit pair: vLLM is better on aggregate output tokens/s at 16 in flight.
<!-- numcheck: ok: an expectation stated before the run -->

### Remaining limits, whatever the result

One model size, one GPU class (T4, which gives vLLM neither bf16 nor FlashAttention 2), the quantized pair has two quantization formats and an older AWQ kernel, answer lengths are matched by selection and not forced (the matched prompts lean towards short answers), one round per cell (three runs only for the decision cell, 2026-12-13), the two repetition penalties differ and answers are sampled (note 7), vLLM shares one prefix cache across requests while Ollama caches per slot (note 3), a free shared Kaggle host, memory is set differently (vLLM reserves 85% of the card; Ollama sizes its own), and answer quality is not graded.
<!-- numcheck: ok: a setting, not a measured figure -->

### Notes before the full run

- **2026-12-01, smoke run 1** (commit `54626fb`, 8 prompts, not a result). vLLM ran its V1 engine. With `VLLM_ATTENTION_BACKEND` unset it chose FlexAttention for the T4: `vllm-awq` ran out of GPU memory on its first request and failed all 8, and `vllm-fp16` compiled while serving (8 tokens/s on the 8 prompts, against 36 for `ollama-fp16`). **Change:** the backend is now `XFORMERS_VLLM_V1`, V1's backend for XFormers. This replaces "unset" in the control of confound 2; everything else stands, the expectation included.
<!-- numcheck: ok: a smoke run of 8 prompts, named as such, not a result -->
- **2026-12-02, smoke run 2** (commit `512faec`, 8 prompts, not a result; files `experiments/serving/results/fair-smoke2-*`). With `XFORMERS_VLLM_V1` both vLLM arms failed all 8 requests: XFormers has no kernel on a T4 for the attention mask V1's paged cache uses, and the engine stopped at the first request. Both Ollama arms passed. **Change:** the backend is now `TRITON_ATTN_VLLM_V1`, V1's own Triton kernels. Later vLLM releases are reported to use it by default on pre-FlashAttention-2 cards ([vLLM issue 25528](https://github.com/vllm-project/vllm/issues/25528); not checked here). It replaces the XFormers backend in the control of confound 2; everything else stands, the expectation included.
<!-- numcheck: ok: a smoke run of 8 prompts, named as such, not a result -->
- **2026-12-13, design changes agreed with the user before any full run** (the numbered notes below; each replaces the text it names, everything else stands, the expectation included).
- **Note 1, sampling.** After #388 the app no longer sends temperature 0: Ollama gets temperature 0.7, top_p 0.8, top_k 20, repeat_penalty 1.1, num_ctx 8192 and num_predict 512; an OpenAI-compatible server gets temperature 0.7, top_p 0.8 and max_tokens 512 (`packages/rag/src/book_rag/providers/ollama.py`, `openai_compat.py`), because temperature 0 made the default model loop. This benchmark measures serving speed, not answer quality, so it keeps the pre-registered fixed sampling, identical on both servers: temperature 0, `max_tokens` 256, no repetition penalty. **Limit: the app's own settings differ** (sampling changes output lengths and so the load). vLLM applies the model's own `generation_config.json` unless told not to (for Qwen: penalty 1.1, top_k 20), so it starts with `--generation-config vllm`, and every request to both servers carries its sampling fields explicitly (`repetition_penalty` 1.0 to vLLM, `repeat_penalty` 1.0 to Ollama's OpenAI endpoint). The probe checks that each server honours the field (the same prompt with penalty 1.0 and 1.8 must give different text). Recorded: the sampling defaults the vLLM log prints at start; mean output tokens per arm are in the report; no arm's output may show a penalty effect.
- **Note 2, warm-up.** Before each concurrency level C, both servers receive C uncounted requests at once, each with its own nonce. This replaces the 4 sequential warm-up requests.
- **Note 3, caching of the shared instructions is allowed** (production-like). The nonce line moves from the top of the system message to the start of the user message, so the system prompt (the same 960 characters in all 208 prompts) is a shared prefix both servers may cache. **Validity:** a pair and level is invalid if any request has more cached tokens than the system-prompt prefix plus one cache block (16 tokens). The prefix is measured by the probe (a request holding only the system message, in the same server). This replaces "more than 2% cached". The probe keeps its positive control (the same prompt twice: almost fully cached) and checks that a unique-line request caches no more than the limit. **Limit:** vLLM shares one cache across requests; Ollama caches per slot (16 slots), so the same prefix is reused differently.
- **Note 4, one round plus a noise check** (replaces three rounds; practice: `findings/serving-benchmark-repeat-runs`). Full mode runs one round of all four arms at 1, 4 and 16 in flight. In the same kernel the decision cell (quantized pair, 16 in flight) runs two more times, each with a server restart, in alternating arm order. **Rule:** a metric differs when the per-request 95% bootstrap intervals (resampled as in #245) do not overlap, **and** the gap is at least 20% of the larger value, **and** the gap exceeds twice the noise (the range of the decision cell's three runs, relative to their median; the larger of the two arms' ranges for that metric). Aggregate output tokens/s has no per-request interval: its interval is the range of the runs available (three in the decision cell, one elsewhere, where only the other two conditions bind). If the noise is large compared with the gaps, the result is reported to the user, who decides on more rounds.
- **Note 5, fallback.** If `vllm-awq` fails on Triton but `vllm-fp16` passes, the 16-bit pair runs, `ollama-q4km` stays as a descriptive arm, and the noise check uses the 16-bit pair at 16 in flight. If both vLLM arms fail, the outcome is a blocked/null finish.
- **Note 6, one question decides.** Only the pre-named question decides (quantized pair, 16 in flight, aggregate output tokens/s: is vLLM better?). Every other verdict in the write-up is labelled exploratory, because of the many comparisons.
- **Note 7, 2026-12-13, after smoke run 3: each server is asked as the app asks it** (the user's decision: mimic the app as closely as possible; before any full run). Replaces note 1, the "Input" row's sampling and `max_tokens`, and the control of confound 6.
  - Ollama is called on its native `/api/chat` with the app's `CHAT_OPTIONS`: temperature 0.7, top_p 0.8, top_k 20, repeat_penalty 1.1, num_ctx 8192, num_predict 512. vLLM is called on `/v1/chat/completions` with the app's request: temperature 0.7, top_p 0.8, max_tokens 512, and without `--generation-config vllm`, so it takes top_k 20 and repetition_penalty 1.1 from the model's `generation_config.json`. A test compares both request bodies with the app adapters' own; the benchmark adds only the nonce line and, for vLLM, `stream_options` to get token counts.
  - **Confound 6** becomes: both servers apply a penalty of 1.1. **Limit:** the two penalties are not the same rule (Ollama looks back 64 tokens; vLLM, as far as its documentation goes, over the prompt and the whole answer).
  - **Limit:** answers are sampled, so they differ between arms and between runs. Total latency is still judged on prompts with matched lengths only, and may not reach 50 of them.
  - The penalty probe runs at temperature 0, so that only the penalty can change the text. Criterion 6 becomes: the vLLM log shows the sampling values taken from the model, and the decision-cell rerun completed.
- **Note 8, 2026-12-13, after smoke run 4, before any full run: vLLM gets FlashInfer** (the user's decision). The kernel installs `vllm[flashinfer]==0.10.2` instead of `vllm==0.10.2`. Why: the official vLLM Docker image ships FlashInfer and a plain `pip install` does not, and sampling is on since note 7, so smoke runs 3 and 4 measured a slower sampling path (PyTorch) than a normal deployment uses. The log of run 4 says so. The smoke pass criteria gain criterion 7.
- **Note 9, 2026-12-13, after smoke run 5, before any full run: FlashInfer is out again** (replaces note 8 and criterion 7). With it, both vLLM arms stopped at start-up on the T4 (smoke evidence, run 5). The kernel installs `vllm==0.10.2` as for smoke run 4. **Limit:** vLLM samples through its PyTorch path, not FlashInfer. This can only cost vLLM speed or change nothing, so it works against vLLM in the deciding question; its size is not measured. The official vLLM image ships FlashInfer; whether it fails the same way on a T4 is not tested. The kernel also differs from run 4's in one setup flag (`uv venv --clear`, so it can be rerun in one session).
- **2026-12-13, hold on the full run** (the user's decision): no full run until the FlashInfer question is worked out, so that a result against vLLM does not have to be rerun for lack of it. Note 9 is the fallback, not yet accepted for the full run. The full-run kernel pushed for note 9 (`book-rag-fair-serving`, version 1) was not run on a GPU.
- **2026-12-14, the hold ends: note 9 stands** (the user's rule, set before probe run 3: if it fails for any reason, no more probes, no FlashInfer, no patch to vLLM). Run 3 failed (see the probe section). The full run uses vLLM's PyTorch sampling path, stated as the limit of note 9. It still waits for the user's yes.
- **Note 10, 2026-12-14, before any full run: FlashInfer is back** (the user's decision to debug in one interactive session, which ends the rule of the entry above; replaces note 9). The kernel installs `vllm==0.10.2` with `flashinfer-python==0.5.3` and puts `/usr/local/nvidia/lib64` in `LIBRARY_PATH` for the servers. The smoke pass criteria gain criterion 7 again. **Limits:** 0.5.3 is newer than the official vLLM 0.10.2 image's FlashInfer (0.3.0, whose sampling kernel fails to launch on a T4: [issue 1697](https://github.com/flashinfer-ai/flashinfer/issues/1697), fixed by [PR 1727](https://github.com/flashinfer-ai/flashinfer/pull/1727)), and the link needs a workaround for the Kaggle image. So the vLLM arms are not the official image as shipped. Smoke run 4 used the PyTorch path, so a new smoke run comes before the full run.
<!-- numcheck: ok: design settings and thresholds fixed before the run, not measured figures -->

### Smoke evidence (run 1, 2026-12-01; 8 prompts, not a result)

Commit `54626fb`, Kaggle T4 (15 GB), one round at 4 in flight. Raw files: `experiments/serving/results/fair-smoke1-*` (n = 8 prompts per arm).

| Check | vllm-awq | vllm-fp16 | ollama-q4km | ollama-fp16 |
|---|---|---|---|---|
| Engine and attention (server log) | V1, FlexAttention | V1, FlexAttention | llama.cpp, flash attention | llama.cpp, flash attention |
| Same prompt sent twice, cached tokens the second time (of 2,873) | no answer | 2,864 | 2,872 | 2,872 |
| Same prompt with a unique first line, cached tokens | no answer | 0 | 0 | 0 |
| Prompt tokens, sum of 8 requests | no answer | 25,856 | 25,856 | 25,856 |
| Output tokens, sum of 8 requests | no answer | 192 | 181 | 192 |
| Failed requests (of 8) | 8 (out of memory) | 0 | 0 | 0 |

What it shows, for the arms that answered (n = 8): both servers do reuse a cached prefix, the unique line stops it, and the arms receive the same number of prompt tokens. It shows nothing about `vllm-awq`, and nothing about the XFormers backend now set.
<!-- numcheck: ok: smoke checks of 8 prompts, named as such, not a result -->

### Smoke evidence (run 3, 2026-12-13; 8 prompts, not a result)

Commit `5cbc554`, Kaggle T4 (15 GB), manual interactive run (tag `smoke3`), one round at 4 in flight plus the decision-cell rerun. Raw files: `experiments/serving/results/fair-smoke3-*` (n = 8 prompts per arm; `fair-smoke3-server-lines.txt` holds the server-log lines the checks rest on).

| Check | vllm-awq | vllm-fp16 | ollama-q4km | ollama-fp16 |
|---|---|---|---|---|
| 1. Engine and attention (server log) | V1, Triton | V1, Triton | llama.cpp, flash attention | llama.cpp, flash attention |
| 2. Failed requests (of 8, per run) | 0 | 0 | 0 | 0 |
| 3. Prompt tokens, sum of 8 requests (runs 1 / 2) | 25,856 / 25,863 | 25,856 | 25,856 / 25,863 | 25,856 |
| 4. Same prompt twice, cached tokens the second time (of 2,873) | 2,864 | 2,864 | 2,872 | 2,872 |
| 4. Unique first line, cached tokens (limit: 203 + 16) | 192 | 192 | 201 | 201 |
| 5. Probe text differs at penalty 1.0 and 1.8 | yes | yes | **no** | **no** |
| 6. Sampling defaults printed by the server | none printed | none printed | not asked | not asked |
| 6. Decision-cell rerun completed | yes | not run | yes | not run |
| Output tokens, sum of 8 requests (run 1) | 271 | 230 | 162 | 230 |
| Wall time, seconds (runs 1 / 2) | 120 / 67 | 86 | 138 / 17 | 45 |

Wall time is from the end of the previous arm (the first from the end of installation, 18:21:43 UTC) to the end of the arm's benchmark, so it holds server start and, for Ollama, the model download; 473 s in all.

**The smoke does not pass as written.** Criterion 5 fails for both Ollama arms. Cause: Ollama 0.40.13's OpenAI-compatible request has no `repeat_penalty` field ([source](https://github.com/ollama/ollama/blob/v0.40.13/openai/openai.go)), so the field is dropped. The penalty in force was still none: the server logged `repeat_penalty = 1.000` for every request, the two 1.8 probes included, and 1.0 is Ollama's default at that version. So confound 6 is controlled, but not by the request field note 1 describes, and `fair_report.py` marks every Ollama pair invalid. Criterion 6: `--generation-config vllm` is in the server's arguments and no default-sampling line appears in the log.
<!-- numcheck: ok: smoke checks of 8 prompts, named as such, not a result -->

### Smoke evidence (run 4, 2026-12-13; 8 prompts, not a result)

Commit `63a7714` (note 7), Kaggle T4 (15 GB), manual interactive run (tag `smoke4`), one round at 4 in flight plus the decision-cell rerun. Raw files: `experiments/serving/results/fair-smoke4-*` (n = 8 prompts per arm; `fair-smoke4-server-lines.txt` holds the server-log lines the checks rest on).

| Check | vllm-awq | vllm-fp16 | ollama-q4km | ollama-fp16 |
|---|---|---|---|---|
| 1. Engine and attention (server log) | V1, Triton | V1, Triton | llama.cpp, flash attention | llama.cpp, flash attention |
| 2. Failed requests (of 8, per run) | 0 | 0 | 0 | 0 |
| 3. Prompt tokens, sum of 8 requests (runs 1 / 2) | 25,856 / 25,863 | 25,856 | 25,856 / 25,863 | 25,856 |
| 4. Same prompt twice, cached tokens the second time (of 2,873) | 2,864 | 2,864 | 2,872 | 2,872 |
| 4. Unique first line, cached tokens (limit: 203 + 16) | 192 | 192 | 201 | 201 |
| 5. Probe text differs at penalty 1.0 and 1.8 | yes | yes | yes | yes |
| 6. Penalty, temperature, top_p, top_k in force (server log) | 1.1, 0.7, 0.8, 20 (model's file) | 1.1, 0.7, 0.8, 20 (model's file) | 1.1, 0.7, 0.8, 20 (request) | 1.1, 0.7, 0.8, 20 (request) |
| 6. Decision-cell rerun completed | yes | not run | yes | not run |
| Cached tokens per counted request (runs 1 / 2) | 192 / 192 | 192 | 201 / 0 | 201 |
| Output tokens, sum of 8 requests (runs 1 / 2) | 195 / 167 | 217 | 192 / 492 | 192 |
| Wall time, seconds (runs 1 / 2) | 102 / 59 | 75 | 133 / 19 | 41 |

Wall time is from the end of the previous arm (the first from the end of installation, 18:55:35 UTC) to the end of the arm's benchmark, so it holds server start and, for Ollama, the model download; 429 s in all.

**The smoke passes all six criteria.** The native Ollama path ran against a real server for the first time: every counted request reports its cached tokens, and the log shows `repeat_penalty = 1.100` for every request but the two that the probe sets to 1.0 and 1.8.

Two limits it found, to carry into the result:

- **Ollama's reuse of the shared system prompt depends on what ran before.** In run 1 each request reused 201 tokens, from the saved state of the probe's system-prompt-only request (`f_keep = 0.990`, which is 201 of 203 tokens). In run 2, a restarted server with no probe, each counted request reused 0. vLLM reused 192 in both. This is within the validity rule (note 3 caps reuse, it does not require it). In the full run the decision cell's first run follows a probe and its reruns do not.
- **vLLM samples without FlashInfer.** Its log says FlashInfer is not available and that it falls back to PyTorch's top-p and top-k sampling. Sampling is on since note 7.
<!-- numcheck: ok: smoke checks of 8 prompts, named as such, not a result -->

### Smoke evidence (run 5, 2026-12-13; 8 prompts, not a result)

Commit `8a7e2af` (note 8, FlashInfer installed), Kaggle T4 (15 GB), manual interactive run (tag `smoke5`). Raw files: `experiments/serving/results/fair-smoke5-*` (`fair-smoke5-server-lines.txt` holds the vLLM log lines).

| Check | vllm-awq | vllm-fp16 | ollama-q4km | ollama-fp16 |
|---|---|---|---|---|
| Server started | **no** | **no** | yes | yes |
| Sampler (server log) | FlashInfer | FlashInfer | llama.cpp | llama.cpp |
| Failed requests (of 8) | not run | not run | 0 | 0 |

**The smoke fails.** FlashInfer installed and vLLM chose it, then its top-p kernel stopped both vLLM engines at start-up, in vLLM's warm-up sampling pass: `TopPSamplingFromProbs failed with error code too many resources requested for launch`. No search result reported this error for a T4 (searched 2026-12-13); the cause is not established.
<!-- numcheck: ok: a smoke run of 8 prompts, named as such, not a result -->

### FlashInfer probe (runs 1 to 3; one function and a server start, not a result)

`flashinfer-probe` kernel, Kaggle T4, manual interactive runs. It calls vLLM 0.10.2's own sampling function on random logits (vocabulary 151936, batch 1, 4 and 16), then starts `vllm serve` with the fair kernel's flags. Raw files: `experiments/serving/results/flashinfer-probe1-*`, `flashinfer-probe2-*` and `flashinfer-probe3-*`.

| Run | FlashInfer | Install | Sampling call | `vllm serve`, both models |
|---|---|---|---|---|
| 1, 2026-12-13, commit `5cec921` | 0.3.0 (the vLLM extra; the control) | yes | fails: `too many resources requested for launch` | not run |
| 1 | 0.4.0 | **no** | not run | not run |
| 2, 2026-12-14, commit `d3d22dc` | 0.3.0 (the control again) | yes | fails as in run 1 | not run |
| 2 | 0.5.3 | yes | **fails at the link step**: `cannot find -lcuda` | does not start, same error |
| 3, 2026-12-14, commit `3ee3de0` | 0.5.3, link fix meant but **not applied** | yes | fails as in run 2 | does not start, same error |

- **0.4.0 cannot be installed.** It requires `apache-tvm-ffi==0.1.0b15`, which has no files on PyPI (resolve-only run on the laptop, so this line is not from the Kaggle logs).
- **0.5.3 did not reach the launch**, so whether it fixes the launch error on a T4 is still not known. It compiles its sampling kernel on first use and links it with `-lcuda`, adding `-L$CUDA_HOME/lib64/stubs`; the linker found no `libcuda.so` on this image. 0.3.0 built on the same image. Hypothesis, still untested: the image has no CUDA stub libraries, and pointing `FLASHINFER_EXTRA_LDFLAGS` at a folder with a `libcuda.so` link to the driver's library is enough.
- **Run 3 did not test that hypothesis.** The probe looked for the driver's `libcuda.so.1` only in `ldconfig -p`, which lists `libcudart` and no `libcuda` on this image, so it made no link and set no `FLASHINFER_EXTRA_LDFLAGS`. The stubs folder `/usr/local/cuda/lib64/stubs` is empty. The probe did not search other folders for the driver's library.
- **Cost of vLLM's PyTorch sampling path** (runs 2 and 3; the same direct call, top-k 20 and top-p 0.8, median of 200 calls after 20 warm-up):

| Batch | 1 | 4 | 16 |
|---|---|---|---|
| Median, ms per call (run 2) | 0.878 | 1.743 | 3.826 |
| Median, ms per call (run 3) | 0.820 | 1.601 | 3.748 |

  This is the sampling call alone. Its share of an engine step was not measured.
<!-- numcheck: ok: a probe of one function on random input, not a result -->

### FlashInfer debugging session (2026-12-14; a start-up check, not a result)

Cells typed into one interactive Kaggle T4 session of the probe notebook, not a committed kernel. The cells and their output: `experiments/serving/results/flashinfer-debug-cells.txt`.

- With `LIBRARY_PATH=/usr/local/nvidia/lib64` and an empty FlashInfer cache, 0.5.3 compiled, linked and ran its top-k and top-p sampling on the T4 (batch 16).
- `vllm serve` started with both models, logged `Using FlashInfer for top-p & top-k sampling` and answered 16 of 16 requests sent at once.
- `FLASHINFER_EXTRA_LDFLAGS` did not reach the link command in the same session, although `jit/cpp_ext.py` reads it. Why is not established.
<!-- numcheck: ok: a start-up check of 16 requests, not a result -->

### Smoke evidence (run 6, 2026-12-14; 8 prompts, not a result)

Commit `8b316df` (note 10, FlashInfer 0.5.3), Kaggle T4 (15 GB), manual interactive run (tag `smoke6`), one round at 4 in flight plus the decision-cell rerun. Raw files: `experiments/serving/results/fair-smoke6-*` (n = 8 prompts per arm; `fair-smoke6-server-lines.txt` holds the server-log lines the checks rest on).

| Check | vllm-awq | vllm-fp16 | ollama-q4km | ollama-fp16 |
|---|---|---|---|---|
| 1. Engine and attention (server log) | V1, Triton | V1, Triton | llama.cpp, flash attention | llama.cpp, flash attention |
| 2. Failed requests (of 8, per run) | 0 | 0 | 0 | 0 |
| 3. Prompt tokens, sum of 8 requests (runs 1 / 2) | 25,856 / 25,863 | 25,856 | 25,856 / 25,863 | 25,856 |
| 4. Same prompt twice, cached tokens the second time (of 2,873) | 2,864 | 2,864 | 2,872 | 2,872 |
| 4. Unique first line, cached tokens (limit: 203 + 16) | 192 | 192 | 201 | 201 |
| 5. Probe text differs at penalty 1.0 and 1.8 | yes | yes | yes | yes |
| 6. Penalty, temperature, top_p, top_k in force (server log) | 1.1, 0.7, 0.8, 20 (model's file) | 1.1, 0.7, 0.8, 20 (model's file) | 1.1, 0.7, 0.8, 20 (request) | 1.1, 0.7, 0.8, 20 (request) |
| 6. Decision-cell rerun completed | yes | not run | yes | not run |
| 7. Top-p and top-k sampling (server log) | FlashInfer | FlashInfer | not asked | not asked |
| Cached tokens per counted request (runs 1 / 2) | 192 / 192 | 192 | 201 / 0 | 201 |
| Output tokens, sum of 8 requests (runs 1 / 2) | 243 / 691 | 653 | 169 / 302 | 189 |
| Wall time, seconds (runs 1 / 2) | 219 / 80 | 92 | 145 / 21 | 43 |

Wall time is from the end of the previous arm (the first from the end of installation, 04:53:40 UTC) to the end of the arm's benchmark, so it holds server start and, for Ollama, the model download; 600 s in all.

**The smoke passes all seven criteria**, and `env.txt` shows `flashinfer` 0.5.3. `fair_report.py` marks no pair invalid. This is the first run of the committed kernel with FlashInfer on a GPU.

- **The first vLLM server of a session starts slower.** From its argument line to its sampling-parameter lines the first `vllm-awq` server took 173 s, against 63 s in run 4. The likely cause is FlashInfer compiling its sampling kernel on first use; the log does not time that step. The later vLLM servers of the same session did not show it.
- **Ollama's reuse of the shared system prompt still depends on what ran before** (201 tokens per request in run 1, after the probe; 0 in run 2), as in run 4.
<!-- numcheck: ok: smoke checks of 8 prompts, named as such, not a result -->

### Smoke pass criteria (rewritten 2026-12-13; the 2026-12-01 text named XFormers)

The smoke run (`fair-smoke`, 8 prompts, 4 in flight) passes when, for all four arms (`vllm-awq` included):

1. the vLLM log shows the V1 engine with the Triton attention backend;
2. 0 failed requests;
3. equal prompt tokens in the two arms of each pair;
4. in the probe, the same prompt twice is almost fully cached the second time, and a unique-line request caches no more than the system-prompt prefix plus one block;
5. the probe shows each server honours the penalty field (different text at 1.0 and 1.8);
6. the vLLM log shows the sampling values taken from the model (note 7), and the rerun of the decision cell (a restarted server, alternating order) completed;
7. the vLLM log shows FlashInfer doing the top-p and top-k sampling (note 10).

Until a smoke run passes, no full run is made and there is no result. History: runs 1 and 2 failed on the T4 (see the notes above); run 3, the first with the Triton backend, failed criterion 5 for Ollama; run 4, after note 7, passed criteria 1 to 6 (evidence above). Run 5 tried FlashInfer under a seventh criterion and failed; note 9 removed both. Note 10 brought FlashInfer and criterion 7 back with another version, so run 4 no longer stands for the full run: smoke run 6 must pass criteria 1 to 7. Run 6 passed all seven (evidence above); the full run still waits for the user's yes.
<!-- numcheck: ok: pass criteria, not measured figures -->

## Results: fair comparison, full run, 2026-12-14 (#339)

**By the pre-registered rule, vLLM is not better: the app stays on Ollama.** In the deciding cell (quantized pair, 16 requests in flight, aggregate output tokens/s, n = 208 requests per run, 3 runs per arm), Ollama produced 98.3 tokens/s (runs 94.4 to 102.7) and vLLM 41.9 (runs 41.4 to 43.9). The gap is 57% of the larger value, against twice the noise (16.8%) and a minimum of 20%. No issue is opened to weigh moving.

**Conditions.** Commit `c8824b1`, kernel `book-rag-fair-serving` version 2, one Kaggle T4 (15 GB) in a manual interactive session, 05:53 to 06:59 UTC. vLLM 0.10.2, torch 2.8.0+cu128, FlashInfer 0.5.3; Ollama 0.40.13. Same 208 prompts as above (mean 3,014 prompt tokens), sampling as in note 7. Raw files: `experiments/serving/results/fair-full-*`; the table below comes from `fair_report.py` on those files with the `fair-full-` prefix removed.

**Validity** (n = 208 requests per arm, level and run): 0 failed requests; equal prompt token counts in the two arms of each pair, request by request; at most 205 cached tokens in any request (limit 219); the probe's controls pass in all four arms; vLLM ran V1 with the Triton backend and FlashInfer sampling; Ollama truncated no prompt. No pair or level is invalid.

| Pair, in flight (n = 208 per cell) | Time to first token p50, s: vLLM / Ollama | Decode tokens/s per request, median: vLLM / Ollama | Aggregate output tokens/s: vLLM / Ollama | Verdict on the aggregate |
|---|---|---|---|---|
| quantized, 1 | 0.79 / 0.33 | 49.9 / 148.5 | 28.1 / 72.4 | exploratory: Ollama better |
| quantized, 4 | 0.84 / 0.40 | 15.7 / 29.5 | 49.7 / 85.7 | exploratory: Ollama better |
| **quantized, 16** | 1.56 / 0.68 | 2.96 / 6.44 | **41.9 / 98.3** | **decision: Ollama better** |
| 16-bit, 1 | 0.77 / 0.29 | 62.5 / 100.9 | 33.8 / 59.9 | exploratory: Ollama better |
| 16-bit, 4 | 0.82 / 0.39 | 18.7 / 20.6 | 53.8 / 66.7 | exploratory: no clear difference |
| 16-bit, 16 | 1.51 / 0.58 | 3.29 / 6.48 | 51.6 / 85.4 | exploratory: Ollama better |

Each cell is one run, except the quantized pair at 16 (median of 3 runs for the aggregate, run 1 for the others). Only the bold verdict decides (note 6).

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

**Limits**, besides those in "Remaining limits" above: FlashInfer is 0.5.3 with a library path workaround, not the official vLLM image's version (note 10); one interactive session on a shared host; both servers ran their settings for this kernel, and no tuning of either was tried; answer quality is not graded.
