# How many requests fit in memory: Ollama and vLLM on one T4 (#670)

**Status:** plan approved by the user on 2027-01-01 and [amended the same day](#amendments-before-any-run), before any run. Not run yet. The notebook is written from the shared template (#668); its design is in [experiments/vllm-memory](../../experiments/vllm-memory/README.md).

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

1. Levels: 16, 32, 48, 64 and 96 requests, starting at 64 (amendment 5). The server is restarted for each level with that many requests allowed at once.
2. At each level, that many different prompts from the speed comparison are sent at the same moment. Each starts with its own line, so no prompt is reused from cache. Answers are forced long (amendment 1) and end at 256 tokens, with the app's sampling settings.
3. Each second, the notebook records the card's memory and, for vLLM, how many requests are running and waiting, and how many were paused. For Ollama it records how much of the model is on the card.
4. An arm that fits at 64 goes up until a level does not fit; otherwise it goes down until one fits (amendment 5). A level is cut off after 5 minutes (amendment 3). The arms run in the order V, O4, O8, so that a lost session still leaves the pair that decides.
5. One round. Memory use follows from the settings, so it should not vary much; the speed figures are descriptive only.
<!-- numcheck: ok: the planned design, not measured figures -->

### Check before the run

One Kaggle session, started by the user, with a pause in the middle:

1. The notebook installs both servers, runs a short check (each arm at 16 and 32 requests, answers of at most 64 tokens; amendment 2), prints a summary and stops.
2. The user gives the summary to the agent, who reviews it: failed requests, prompt token counts, the vLLM engine and its attention backend, speed that looks wrong, and whether memory, waiting requests and the model's place on the card were recorded.
3. If it is fine, the user runs the remaining cells in the same session. If not, the real run does not start.

Automatic conditions alone would catch only the faults someone thought of. An agent cannot see a running interactive session, so the pause is what makes the review possible, and it saves a second setup. Check figures are not results.
<!-- numcheck: ok: the planned design, not measured figures -->

### Amendments before any run

All made on 2027-01-01: the first four before the notebook existed, the fifth after it was written.

1. **Long answers are forced** (the user's decision). Most of the app's answers are about 24 to 35 tokens long. At 96 requests, vLLM needs about 110 s to read all prompts (calculated: 96 times the 1.14 s to the first token at one request in the 3B run), while an answer of 35 tokens would end after about 30 s. Early requests would leave before the last ones start, so the memory would never fill, and the level would look like one that does not fit. Each prompt now ends with a line that asks for a word-for-word copy of the passages, the same on both servers. vLLM is also told to ignore the end-of-answer token; Ollama's API has no such setting. **Limit:** this is a heavier load than the app's. The capacities are for requests that all hold their longest answer.
2. **The check uses 64 tokens, not 16,** so that 32 requests can be in progress together. It also loads Ollama once with 96 requests of 8,192 tokens allowed, which cannot fit, to confirm that the notebook sees a model that is partly off the card.
3. **"Not measured" is a third outcome.** If vLLM never had all requests in progress although its memory was under 90% full and nothing was paused, memory did not decide, and the level is "not measured", not "does not fit". The same holds for a level cut off after 5 minutes before all were in progress. A level cut off later can still fit; it is not usable.
4. **Time:** about 70 minutes of work, not 50 (see Time).
5. **The run starts at 64 requests** (the user's decision), instead of climbing from 16. Climbing was expected to take 13 levels over the three arms, this order 7. **Limit:** an arm has no speed figures for the levels it skips, and a level that only one server ran has no prompt token count to compare; the check for cut prompts in the server log still applies. Time: about 55 minutes of work.
<!-- numcheck: ok: design changes and calculated times, and lengths of an earlier run, not results -->

### Rules

- **A level fits** when all of these hold: no request fails; no prompt is cut short; all requests are in progress together at some moment, with none paused; and the whole model stays on the card. The last one matters because Ollama does not have to fail when memory runs out: it can move part of the model to the processor and go on much more slowly.
- **Capacity** is the highest level that fits. If the level above it is "not measured" rather than "does not fit", the capacity is "at least" that level.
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

About 55 minutes of work on Kaggle's free T4 in one session, plus the pause: about 20 minutes of setup and check, then about 35 for the run (7 levels if the expectation holds, at most 15, each with a server start of 0.5 to 2 minutes and at most 5 minutes of requests). Basis: the 3B run above answered 208 prompts in 274 s (vLLM) and 326 s (Ollama) at 16 requests; here each arm answers at most 256. Installing vLLM and restarting the servers is a rough guess. The user starts the notebook, passes on the check's summary within the hour Kaggle allows an idle session, and starts the second part: about 10 minutes of hands-on time.
<!-- numcheck: ok: a time estimate -->

### Limits, whatever the result

- One model, one old card, one round.
- Prompts of nearly equal length. Prompts of mixed length would waste more of Ollama's reserved space and so favour vLLM.
- The servers get different budgets: vLLM 85% of the card, Ollama what it finds free. This slightly favours Ollama.
- The two 4-bit formats differ, and answer quality is not graded.
<!-- numcheck: ok: a setting, not a measured figure -->
