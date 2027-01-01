# How many requests fit in memory: Ollama and vLLM on one T4 (#670)

**Status:** plan only, 2027-01-01. Not run, and not approved yet. The notebook is written after approval, from the shared template (#668).

**Question.** On the same graphics card, how many requests at once can each server hold, and is the card still fast enough to be usable there?

**Why ask.** In the [speed comparison](vllm-concurrency.md) memory was not a limit: with the 0.5B model at 16 requests, Ollama used 2.2 GiB of a 15 GB card. Ollama reserves the full context for every request when it loads the model ([its start command](https://github.com/ollama/ollama/blob/v0.40.13/llm/llama_server.go): context times parallel requests). vLLM hands the same memory out in blocks as the text grows ([vLLM README](https://github.com/vllm-project/vllm/blob/main/README.md), PagedAttention).

**What the result can change.** Not the app's default: it stays on Ollama whatever comes out. The result says at what load, and for what reason, a move to vLLM would be worth testing.

## Fixed before the run (2027-01-01)

Plan: Opus 5.6, 2027-01-01, not checked by anyone else.

**Seen before the rules were written:** the [3B run of 2026-11-28](vllm-concurrency-history.md#results-qwen25-3b-2026-11-28-not-the-model-the-app-ships). At 16 requests Ollama used 6,961 MiB, and the median writing speed per request was 2.59 tokens/s on vLLM and 2.36 on Ollama (n = 208 each).
<!-- numcheck: ok: figures of an earlier run, with its sample size -->

### Arms

Qwen2.5 3B, 4-bit, on one Kaggle T4. This is **not the model the app ships** (0.5B). With 0.5B, Ollama's memory would last to about 145 requests, so a memory limit could hardly be reached.

| Arm | Server | Space per request |
|---|---|---|
| O8 | Ollama 0.40.13, Q4_K_M | 8,192 tokens, the app's setting |
| O4 | Ollama 0.40.13, Q4_K_M | 4,096 tokens, enough for these prompts (about 3,000 tokens) and their answers |
| V | vLLM 0.10.2, AWQ, 85% of the card | as needed, at most 8,192 tokens |
<!-- numcheck: ok: settings and a calculated limit, not measured figures -->

O4 is there for fairness: a user short of memory would lower this setting first. Without O4, the result would partly measure a setting that is larger than needed.

### Procedure

1. Levels: 16, 32, 48, 64 and 96 requests. The server is restarted for each level with that many requests allowed at once.
2. At each level, that many different prompts from the speed comparison are sent at the same moment. Each starts with its own line, so no prompt is reused from cache. Answers are at most 256 tokens, with the app's sampling settings.
3. Each second, the notebook records the card's memory and, for vLLM, how many requests are running and waiting, and how many were paused. For Ollama it records how much of the model is on the card.
4. An arm stops after its first level that does not fit, or after 5 minutes at one level.
5. One round. Memory use follows from the settings, so it should not vary much; the speed figures are descriptive only.
<!-- numcheck: ok: the planned design, not measured figures -->

### Rules

- **A level fits** when all of these hold: no request fails; no prompt is cut short; all requests are in progress together at some moment, with none paused; and the whole model stays on the card. The last one matters because Ollama does not have to fail when memory runs out: it can move part of the model to the processor and go on much more slowly.
- **Capacity** is the highest level that fits.
- **vLLM fits more** when its capacity is at least 1.5 times O4's. If it beats only O8, the finding is "the setting was too large", not "vLLM fits more". The factor 1.5 is our own guess: a smaller gap could come from the few levels tested. If vLLM fits at 96, its capacity is reported as "96 or more".
- **Usable** means at most 2 s to the first token and at least 5 tokens/s per request, each met by 99% of requests. These are the limits MLPerf sets for its Llama 2 70B chat test ([rules](https://github.com/mlcommons/inference_policies/blob/master/inference_rules.adoc): 2,000 ms and 200 ms per token). Here all requests arrive at once, which is harsher than MLPerf's spread-out arrivals, so the result names the median too.
- **Not valid:** a level where the two servers received different prompt token counts, or a run where the vLLM log shows an engine other than V1.
<!-- numcheck: ok: thresholds of a decision rule fixed before the run -->

### Expectation, so it can be wrong

Calculated from the model's published settings (36 KiB of memory per token), not measured:

| Arm | Requests that should fit | Highest level expected to fit |
|---|---|---|
| O8 | about 43 | 32 |
| O4 | about 86 | 64 |
| V | about 99 | 64 or 96 |

- So vLLM should clearly beat O8 and may not clearly beat O4, because these prompts nearly fill 4,096 tokens.
- No arm should be usable at any level: at 16 requests both servers already wrote fewer than 3 tokens/s per request. If so, this card runs out of speed before it runs out of memory.
<!-- numcheck: ok: an expectation stated before the run, with a calculated memory size -->

### Time

About 40 minutes on Kaggle's free T4 for the run, after a check run of about 15 minutes with 2 levels and short answers. Basis: the 3B run above answered 208 prompts in 274 s (vLLM) and 326 s (Ollama) at 16 requests; here each arm answers at most 256. Installing vLLM and restarting the servers is a rough guess. About 5 minutes of the user's time to start each run.
<!-- numcheck: ok: a time estimate -->

### Limits, whatever the result

- One model, one old card, one round.
- Prompts of nearly equal length. Prompts of mixed length would waste more of Ollama's reserved space and so favour vLLM.
- The servers get different budgets: vLLM 85% of the card, Ollama what it finds free. This slightly favours Ollama.
- The two 4-bit formats differ, and answer quality is not graded.
<!-- numcheck: ok: a setting, not a measured figure -->
