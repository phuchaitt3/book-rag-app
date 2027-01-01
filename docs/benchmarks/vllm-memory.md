# How many requests fit in memory: Ollama and vLLM on one T4 (#670)

**Status:** run on 2027-01-01; [results](#results-2027-01-01) below. The user approved the plan the same day, and it was [amended](#amendments) before the run. The notebook's design is in [experiments/vllm-memory](../../experiments/vllm-memory/README.md).

**Question.** On the same graphics card, how many requests at once can each server hold, and is the card still fast enough to be usable there?

**Why ask.** In the [speed comparison](vllm-concurrency.md) memory was not a limit: with the 0.5B model at 16 requests, Ollama used 2.2 GiB of a 15 GB card. Ollama reserves the full context for every request when it loads the model ([its start command](https://github.com/ollama/ollama/blob/v0.40.13/llm/llama_server.go): context times parallel requests). vLLM hands the same memory out in blocks as the text grows ([vLLM README](https://github.com/vllm-project/vllm/blob/main/README.md), PagedAttention).

**What the result can change.** Not the app's default: it stays on Ollama whatever comes out. The result says at what load, and for what reason, a move to vLLM would be worth testing.

## Results (2027-01-01)

**By the rule fixed before the run, vLLM fits more requests than Ollama, but only at the rule's edge, and the gap may come from the levels we chose.** vLLM held 96 requests, Ollama with 4,096 tokens per request held 64, and 96 / 64 is exactly the 1.5 the rule asks for. No level was usable: this card runs out of speed long before it runs out of memory. The app stays on Ollama, as decided before the run.

| Arm | Highest level that fits | Next level up |
|---|---|---|
| V: vLLM | **96 or more** | none tried |
| O4: Ollama, 4,096 tokens per request | **64** | 96 does not fit: 31 of 37 layers on the card |
| O8: Ollama, 8,192 tokens per request (the app's setting) | **32** | 48 does not fit: 30 of 37 layers on the card |
<!-- numcheck: ok: capacities; each level is one run of as many requests as its name says -->

### How far the 1.5 can be trusted

- **Measured:** O4's limit is somewhere from 64 to 95, because nothing between 64 and 96 was tried. vLLM's limit was not reached, because nothing above 96 was tried. So the true ratio could be smaller or larger than 1.5.
- **vLLM at 96 only just fitted.** Its memory was 98.6% full at the peak. The 96 prompts and answers add up to 317,221 tokens, more than the 297,184 it has room for. No request was paused only because the first answers ended (337.4 s) right at the peak (337.2 s) and freed their space.
- **Calculated after the run, not measured:** with every request at its full length, vLLM has room for about 90 (297,184 tokens, 3,304 per request). O4 has room for about 81 (it put at most 13,695 MiB on the card, used 11,219 MiB at 64 requests, and needs 144 MiB for each further one). That is a ratio of about 1.1. Levels between 64 and 96 would settle it.
- **Firmer: the app's setting of 8,192 tokens costs Ollama capacity.** O8 held 32 where O4 held 64 and vLLM 96, with the same prompts. These prompts need at most 3,805 tokens with their answer, so more than half of each reserved space stayed empty.
<!-- numcheck: ok: one run per level, as many requests as the level's name says; calculated values are marked -->

### Every level

One run per level; n is the number of requests. Medians are over the requests.

| Level | n | Verdict | Cut off at 600 s | Answers that reached 256 tokens | First token, median / worst | Writing speed per request, median | Peak card memory |
|---|---|---|---|---|---|---|---|
| V 64 | 64 | fits | 0 | 64 | 87.6 / 181.8 s | 1.59 tokens/s | 13,321 MiB |
| V 96 | 96 | fits | 0 | 96 | 142.0 / 288.6 s | 1.17 tokens/s | 14,903 MiB |
| O4 64 | 64 | fits | 0 | 31 | 52.7 / 118.9 s | 1.90 tokens/s | 11,365 MiB |
| O4 96 | 96 | does not fit | 47 | 11 | 242.0 / 594.4 s (72 requests) | 0.64 tokens/s | 13,905 MiB |
| O8 32 | 32 | fits | 0 | 19 | 26.1 / 52.3 s | 3.22 tokens/s | 11,373 MiB |
| O8 48 | 48 | does not fit | 10 | 18 | 159.4 / 437.9 s | 0.64 tokens/s | 13,749 MiB |
| O8 64 | 64 | does not fit | 48 | 1 | 213.9 / 595.8 s (43 requests) | 0.35 tokens/s | 13,505 MiB |

- **Usable: no level.** No request at any level had its first token within 2 s, and only 3 (O8 at 32, n = 32) wrote at least 5 tokens/s. All requests arrive at once here, and the prompts are long.
- **Do not compare the two servers' speeds at 64.** Only 31 of O4's 64 answers reached 256 tokens, against all 64 of vLLM's. The design excludes the comparison when under half do, because the servers did not do the same work.
- **When Ollama runs out of memory it does not fail.** It moves layers of the model to the processor and becomes very slow: at 96 requests, 24 of O4's 96 had no first token after 10 minutes.
- In the two rows with a number in brackets, the first-token figures leave out requests that never got one, so the real wait was longer.
<!-- numcheck: ok: n is given in the table's second column -->

### Validity

- 0 failed requests. 113 prompts were counted by more than one arm and 0 counts differ; the largest prompt is 3,549 tokens. The other prompts ran on one server only or were cut off, so they have no second count. Ollama's log shows no cut prompt.
- vLLM ran its V1 engine with the Triton backend.
- The longer cut-off (amendment 6) did not decide the result: at 96, all requests were in progress at 286 s with none paused, inside the old limit of 300 s. It did let that level run to its end (374 s).
- The notebook's printed "p50" values were maxima, a script fault. The verdicts do not use them. The medians here are recalculated from the saved requests, and the fixed script gives all seven verdicts again.
<!-- numcheck: ok: counts over the whole run, 464 requests -->

### Against the expectation

| Expected | Result |
|---|---|
| O8 fits 32, O4 fits 64, V fits 64 or 96 | Right |
| vLLM clearly beats O8 | Right: 96 against 32 |
| vLLM may not clearly beat O4 | Open: it meets the rule exactly at its edge |
| No level is usable | Right |
<!-- numcheck: ok: capacities from the table above -->

**When a move to vLLM would be worth testing:** when many requests must be held at once, their lengths vary a lot or stay far below the reserved size, and the card is fast enough to serve them. None of this is shown by this run, which had one old card and prompts of nearly equal length. A cheaper first step for Ollama is a smaller context per request.

**Conditions.** Commit `804176a`, notebook version 2 (tag v2), 2027-01-01, 10:10 to 11:24 UTC. One Kaggle T4 (15 GB) of the two in the session. vLLM 0.10.2, torch 2.8.0+cu128, FlashInfer 0.5.3; Ollama 0.40.13; Qwen2.5 3B in 4 bits, **not the model the app ships**. Work took 64.2 minutes against about 55 estimated, plus 9.7 idle. Requests, readings, verdicts and the log lines that matter are in [results](../../experiments/vllm-memory/results/); the full server logs were not kept.
<!-- numcheck: ok: conditions and times, not results -->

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

### Amendments

All made on 2027-01-01, before the run: the first four before the notebook existed, the fifth after it was written, the sixth after the check.

1. **Long answers are forced** (the user's decision). Most of the app's answers are about 24 to 35 tokens long. At 96 requests, vLLM needs about 110 s to read all prompts (calculated: 96 times the 1.14 s to the first token at one request in the 3B run), while an answer of 35 tokens would end after about 30 s. Early requests would leave before the last ones start, so the memory would never fill, and the level would look like one that does not fit. Each prompt now ends with a line that asks for a word-for-word copy of the passages, the same on both servers. vLLM is also told to ignore the end-of-answer token; Ollama's API has no such setting. **Limit:** this is a heavier load than the app's. The capacities are for requests that all hold their longest answer.
2. **The check uses 64 tokens, not 16,** so that 32 requests can be in progress together. It also loads Ollama once with 96 requests of 8,192 tokens allowed, which cannot fit, to confirm that the notebook sees a model that is partly off the card.
3. **"Not measured" is a third outcome.** If vLLM never had all requests in progress although its memory was under 90% full and nothing was paused, memory did not decide, and the level is "not measured", not "does not fit". The same holds for a level cut off after 5 minutes before all were in progress. A level cut off later can still fit; it is not usable.
4. **Time:** about 70 minutes of work, not 50 (see Time).
5. **The run starts at 64 requests** (the user's decision), instead of climbing from 16. Climbing was expected to take 13 levels over the three arms, this order 7. **Limit:** an arm has no speed figures for the levels it skips, and a level that only one server ran has no prompt token count to compare; the check for cut prompts in the server log still applies. Time: about 55 minutes of work.
6. **A level is cut off after 600 s, not 300 s** (the user's decision, made after the check and before the run, in the open session). The check showed that vLLM needs about 3 s per prompt, not the 1.14 s assumed in amendment 1. Reading 96 prompts would then take about 290 to 310 s, so the old limit could have ended the level before all requests were in progress. No other rule changed.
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
