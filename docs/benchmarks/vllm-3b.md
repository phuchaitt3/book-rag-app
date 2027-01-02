# Ollama against vLLM with a 3B model (#677)

Plan: Opus 5.6, 2027-01-02, test and staging chosen by the user, details not checked by anyone else. Status: **nothing has run.** The notebook is built from [experiments/vllm-3b/run.py](../../experiments/vllm-3b/run.py).

## Question

The fair comparison with Qwen2.5 0.5B ([result](vllm-concurrency.md)) had Ollama ahead. Does that hold with Qwen2.5 3B, on the same card, prompts and server versions?

## No winning rule, on purpose

The user decided on 2027-01-02 to look at the numbers first and decide later what they mean. So:

- The result is **descriptive**. The page may say "Ollama 1.3 times vLLM in this run", never "better by the rule".
- A rule chosen after the numbers are known is labelled as chosen afterwards.
- Against picking the flattering number, the report always gives all of the figures under "What is reported", whatever they show.

The earlier rule (a 20% gap, and twice the run-to-run noise) may be quoted as a yardstick, named as such.
<!-- numcheck: ok: a rule's threshold, not a measured figure -->

## What runs

| | vLLM 0.10.2 | Ollama 0.40.13 |
|---|---|---|
| Model | `Qwen/Qwen2.5-3B-Instruct-AWQ` | `qwen2.5:3b-instruct` (Q4_K_M) |
| Settings | `--quantization awq --dtype half --max-model-len 8192 --gpu-memory-utilization 0.85 --max-num-seqs 16 --enable-prompt-tokens-details` | `OLLAMA_NUM_PARALLEL=16`, `OLLAMA_CONTEXT_LENGTH=8192` |
| Engine | V1, Triton backend, FlashInfer 0.5.3 | every layer on the card |

- **Same as the 0.5B test:** one Kaggle T4, the same 208 prompts (sha256 `fe229f2ef7fe39a70e973dfd470c2620179f4b4e1106fa94394b909414a5c0f0`), a unique first line in each user message that is the same for both servers, as many uncounted warm-up requests as requests in flight, at most 512 answer tokens, one server on the card at a time.
- **Changed, the repetition penalty:** the app sends Ollama a penalty of 1.1 and sends vLLM none, so vLLM takes the model's own. For 0.5B that is 1.1 as well; for 3B it is 1.05 ([model file](https://huggingface.co/Qwen/Qwen2.5-3B-Instruct-AWQ/raw/main/generation_config.json)). Left alone, the servers would differ and answer lengths could too. So vLLM requests carry `repetition_penalty` 1.1 and `top_k` 20 explicitly. The rest of the sampling is the app's: temperature 0.7, top_p 0.8.
- **One request at a time uses the first 64 prompts,** not 208. In the 0.5B data the first 64 give nearly the same medians as all 208 (vLLM 0.78 against 0.79 s to the first token, 50.4 against 49.9 tokens/s; Ollama 0.33 and 0.33 s, 151 against 149). It saves about 10 minutes.
- **Dropped:** 4 requests in flight and the 16-bit pair.
<!-- numcheck: ok: settings, and medians over n = 64 and n = 208 requests as stated -->

## Stages

Each stage saves its data before the next, and a later stage happens only if the earlier one is worth building on.

| Stage | What | Time on Kaggle (estimate) |
|---|---|---|
| Check | Both servers start; 16 requests at once and 2 single ones each; prints the validity list below | about 15 min, installation and model download included |
| Round 1 | vLLM then Ollama, each: 1 in flight (64 prompts), then 16 in flight (208 prompts) | about 20 min |
| Rounds 2 and 3, optional | 16 in flight only, servers restarted; Ollama first in round 2, vLLM first in round 3 | about 14 min each |

- **After round 1 the user decides** whether rounds 2 and 3 are worth it. Reason: the first run may show that the notebook needs a change, and then repeats are wasted.
- **Advice for that decision:** repeat if round 1 is valid and the servers are closer than about 30% on either speed figure at 16 in flight; do not if the gap is larger. In the 0.5B test three runs of one server varied by up to 8.4%, so a large gap is not chance. The 30% is our own guess.
- The notebook's second cell runs the next round that is missing, so the user presses play once per round and can stop after any of them.
- A round that changes any setting starts a new series and is never pooled with the old one.
- Basis of the times: the first 3B run took 274 s (vLLM) and 326 s (Ollama) for 208 prompts at 16 in flight, and 447 s and 435 s one at a time. vLLM then ran an older engine, so its times may differ.
<!-- numcheck: ok: durations of single runs over n = 208 requests, and a guess named as such -->

## Validity

A cell that fails one of these has no result; fix the cause and run that round again.

- No failed request.
- Equal prompt token counts on both servers, request by request.
- At most 219 cached prompt tokens per request (the shared instructions plus one block, the limit of the 0.5B test).
- vLLM log: V1 engine, Triton backend, FlashInfer sampling, no paused request.
- Ollama log: 16 slots of 8,192 tokens, all layers on the card, no cut prompt.
<!-- numcheck: ok: limits fixed before the run -->

## What is reported

For each server at 1 and at 16 in flight, per round:

- **Requests per second and output tokens per second, always side by side,** with the mean and median answer length. Tokens per second flatters the server that writes longer answers, requests per second the one that writes shorter ones, so the real lead is between the two.
- Time to first token, p50 and p95. Writing speed per request, median.
- **The same two speeds over the busy part only:** from the start until the last prompt is sent. In the 0.5B test one answer that ran to 512 tokens took 156 s of a 176 s vLLM run, so a few endless answers can stretch a whole run. Requests/s counts answers finished in that time; tokens/s spreads each answer's tokens evenly between its first and last token.
- Answers that hit 512 tokens. Peak memory of the card.
<!-- numcheck: ok: one request of one 0.5B run (n = 208), named as such -->

**One clue, not a proof.** vLLM wrote 49.9 tokens/s with one request and 0.5B. If 3B on the same engine is about as fast (40 or more), a cost per token that does not depend on model size is the likely limit for 0.5B. If it is clearly slower, that guess loses its main support. The 40 is our own guess.
<!-- numcheck: ok: the 0.5B figure is a median over n = 208 requests -->

**Expectation, so it can be wrong:** at 16 in flight the servers are within 20% of each other on both speeds; with one request Ollama writes faster.

## What it cannot show

Anything about other cards, long answers or answer quality. The two 4-bit formats differ, vLLM's 4-bit code for this old card is an older one, and neither server is tuned. A difference from the 0.5B result can also come from the different session and answer lengths, not only from model size. The app's default model stays 0.5B whatever the result.
