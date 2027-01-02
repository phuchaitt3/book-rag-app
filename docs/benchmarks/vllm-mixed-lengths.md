# Mixed lengths: how many requests Ollama and vLLM hold, and how long users wait (#677)

**Status:** plan, waiting for the owner's approval. Nothing has run.

**Questions.** One Kaggle T4, Qwen2.5 3B in 4 bits, many short requests and a few long ones, all sent at once:

1. **Memory:** how many requests can each server hold at the same time?
2. **Waiting:** do users get their first word sooner from vLLM?

**Why ask.** In the [memory test](vllm-memory.md) every prompt was about 3,000 tokens, so it nearly filled the 4,096 tokens Ollama sets aside per request, and the gap was small and uncertain. vLLM hands memory out as a text grows, so it should gain when a few long requests force Ollama to make every space large. That is calculated, not measured.

**What the result can change.** Not the app's default, and not [ADR 0013](../adr/0013-hosted-answer-model-first.md): the app's own prompts are all long, and the 3B model is not the one it ships. The result says for which kind of load vLLM is worth its extra work.

## Plan (2027-01-02)

Plan: Opus 5.6, 2027-01-02, not checked by anyone else.

**Seen before the rules were written:** all results of the [speed comparison](vllm-concurrency.md) and the [memory test](vllm-memory.md).

### The requests

Made from the 208 prompts of the speed comparison (same file and checksum as the memory test), so the text is the app's own.

- **Long (1 in 10):** the whole prompt with its 6 passages, about 3,000 tokens.
- **Short (9 in 10):** the same prompt with only its first passage, about 840 tokens on average (estimated from the number of characters).
- Positions 1, 11, 21 and so on are long. Both servers get the same requests in the same order. Beyond 208, prompts are used again.
- Each request starts with its own line, **at the very beginning of the system message**, so that no server saves memory or time by sharing a common beginning. In the memory test the line stood in the user message; with short prompts the shared part before it would matter more.
- Each ends with the memory test's line that asks for a word-for-word copy of the passages. Answers end at 256 tokens.

**The mix is made up** to show the effect. It does not describe real users of this app. With another mix the gap would be another size.
<!-- numcheck: ok: the planned design and an estimate, not measured figures -->

### Servers

Versions and settings as in the memory test, except:

| Server | Setting |
|---|---|
| Ollama | 4,096 tokens per request, the smallest of the tested settings that holds the long ones with their answers (at most 3,805 in the memory test) |
| vLLM | at most 4,096 tokens per request, so both allow the same longest text; 85% of the card, as before |
<!-- numcheck: ok: settings, and a maximum from the earlier test -->

### Runs, in this order

| Run | Requests | What it is for |
|---|---|---|
| O-fit | 80 spaces, one tiny request | Question 1: does Ollama load with 80 spaces and keep the whole model on the card? 64 did, 96 did not |
| V-200 | 200 mixed | Question 2 |
| O-200 | the same 200, with 80 spaces if O-fit passes, otherwise 64 | Question 2. The others wait in Ollama's queue, as they would in use |
| V-300 | 300 mixed, answers forced to 256 tokens | Question 1: more than should fit, so vLLM's limit shows |

- Answers are not forced in V-200 and O-200, because Ollama has no such setting. Their lengths are reported next to the waiting times.
- Requests still open after 600 s are cut off. One without a first word by then counts as waiting 600 s.
- Every second the notebook records what the memory test recorded.
<!-- numcheck: ok: the planned design, not measured figures -->

**Left out, and why:** Ollama above 80 spaces (96 did not fit, and its reserved memory does not depend on how long the prompts are), 8,192 tokens per request (known to be too large a setting), and small loads (the speed comparison has them, for long prompts only).

### Rules

**Question 1, memory**

- **Ollama's limit** is 80 if the whole model stays on the card in O-fit and during O-200, otherwise 64.
- **vLLM's limit** is the most requests in progress at the same moment in V-300 before the first one is paused. Early answers are still short then, so this is slightly generous. The number calculated for full-length answers is reported next to it.
- **vLLM holds more** if both numbers are at least 1.5 times Ollama's limit (the memory test's factor, our own guess).
- If vLLM's memory was never at least 90% full in V-300, memory did not decide, and its limit is "at least" the number seen.

**Question 2, waiting**

- The deciding number is the **median time to the first word** over the 200 requests.
- **One server is better** if its median is at least 40% lower than the other's. Under 20% is "no clear difference".
- **Between 20% and 40%, one run is not enough:** V-200 and O-200 are each repeated twice, in the order O, V, V, O. Then a server is better if its middle value is at least 20% lower and the two servers' three values do not overlap. Without the repeats, the result is "not decided".
- The 20% is the speed comparison's minimum. The 40% is our own guess: twice that minimum, because one run does not show the noise.
- Reported, but not deciding: the slowest 5% of waits, when the last answer ended, requests finished per second, answer lengths, and how many requests met the memory test's "usable" limits.

**Not valid:** the two servers count different prompt tokens for the same request, a request fails, a prompt is cut short, Ollama's log shows another space per request than 4,096, or vLLM runs an engine other than V1. If part of Ollama's model leaves the card during O-200, that run is repeated with 64 spaces.

**Both questions are reported, whichever way they go.** "vLLM holds more but nobody gets an answer sooner" is a possible result.
<!-- numcheck: ok: thresholds of a decision rule fixed before the run -->

### Expectation, so it can be wrong

Calculated, not measured:

| | Expected | Why |
|---|---|---|
| Ollama's limit | 80 | its memory was calculated to last to about 81 |
| vLLM's limit | about 226 at full length | room for 297,184 tokens, about 1,060 per prompt plus 256 for the answer |
| Median wait for the first word | no clear difference | vLLM starts more requests at once, but in the memory test it read prompts more slowly on this card (about 1,050 tokens a second against 1,640) |
| Usable for real users | no | 200 requests at the same moment are too many for this card |
<!-- numcheck: ok: calculated expectations, from figures of the earlier test -->

### Check before the run

As in the [memory test](vllm-memory.md#check-before-the-run): one session with a pause. The check runs each server with 16 mixed requests and answers of 64 tokens, then O-fit. The reviewer also looks at the token counts: the median short prompt must be under 1,000 tokens and the longest prompt with its answer under 4,096.
<!-- numcheck: ok: the planned design, not measured figures -->

### Time

- **Kaggle:** about 35 to 45 minutes. Basis: the memory test (same card, model and versions), where 96 long requests, about as much text as V-300, took 374 s on vLLM. Installing and the check are about 15 minutes of it, a rough guess.
- **Repeats, only if needed:** about 20 minutes more.
- **The owner:** about 5 minutes of clicks: start, copy the summary, start the second cell.
<!-- numcheck: ok: time estimates, and one duration from the earlier test -->

## Limits known in advance

One old card, one model size, one made-up mix, one run per size, all requests at the same moment, and answer quality not graded. vLLM sets aside 85% of the card and Ollama what it needs; the tests compare what each can hold with those settings, not memory used.
<!-- numcheck: ok: settings of the planned design, not results -->
