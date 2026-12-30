# Cost of the answer model: a vendor or our own graphics card (#498)

2026-12-24. A calculation from measured throughput and published prices; no paid call was made. The decision is in [ADR 0013](../adr/0013-hosted-answer-model-first.md). [hosting_cost.py](../../experiments/serving/hosting_cost.py) prints every number in the first two tables.

**Result.** At the prices of Claude Haiku 5.5 or gpt-6-luna, a rented T4 costs the same as the vendor at about 1,670 questions an hour, or 40,000 a day if the load is even. The 3B model reaches only about 1,720 an hour on that card with one request at a time, so it does not become clearly cheaper. The 0.5B model reaches about 5,840 an hour and does, but its answer quality is not measured (#287). **This compares cost, not quality.**

## Vendor cost and crossing point

Per question: 3,014 prompt tokens and 45 answer tokens (means of the 208 app prompts and of the 0.5B run). Prices in USD, input / output per million tokens, read on the vendors' own pages on 2026-12-24. The last two columns give the questions per hour at which the card costs the same as the vendor.

| Vendor | Price | Per 1,000 questions | T4 at 0.54/h | A5000 at 0.27/h |
|---|---|---|---|---|
| [Claude Haiku 5.5](https://platform.claude.com/docs/en/about-claude/pricing), [gpt-6-luna](https://developers.openai.com/api/docs/pricing) | 0.10 / 0.50 | 0.32 | 1,670 | 830 |
| [Gemini 3.5 Flash-Lite](https://ai.google.dev/gemini-api/docs/pricing) | 0.30 / 2.50 | 1.02 | 530 | 270 |
| [DeepInfra Llama 3.1 8B Turbo](https://deepinfra.com/pricing) | 0.02 / 0.04 | 0.06 | 8,700 | 4,350 |

Card prices: [Modal](https://modal.com/pricing) T4 0.000150 per second (processor and memory cost extra) and [RunPod](https://www.runpod.io/pricing) RTX A5000. **Throughput on an A5000 is not measured**: its column shows cost only.

How the Haiku crossing point on a T4 moves:

- Every answer at the app's 512-token cap: 970 an hour.
- The vendor counts 1.5 times as many tokens: 1,110 an hour. The 3,014 tokens come from the Qwen tokenizer; vendors count the same Vietnamese text differently, and this was not measured.
- Two cards, so that one can fail: twice the crossing point.

## What one T4 can serve

Measured on a Kaggle T4, n = 208 requests per level, no errors ([method and limits](vllm-concurrency.md); [the 3B run](vllm-concurrency-history.md#results-qwen25-3b-2026-11-28-not-the-model-the-app-ships)). Cost is for a card that is never idle.

| Model, server | In flight | Questions per hour | USD per 1,000 | p95 whole answer |
|---|---|---|---|---|
| 0.5B, Ollama (run 1 of 3) | 1 | 5,840 | 0.09 | 1.4 s |
| | 16 | 7,400 | 0.07 | 26 s |
| 3B, Ollama | 1 | 1,720 | 0.31 | 3.7 s |
| | 16 | 2,300 | 0.24 | 66 s |
| 3B, vLLM | 1 | 1,680 | 0.32 | 4.0 s |
| | 4 | 2,430 | 0.22 | 14 s |
| | 16 | 2,730 | 0.20 | 51 s |

More requests at once raise throughput a little and the wait a lot, so usable capacity is near the "1 in flight" rows. The 3B runs used temperature 0 and a 256-token cap; the 0.5B runs used the app's sampling and 512. The Kaggle host is not Modal's.

DeepInfra's crossing point (8,700 an hour) is above everything measured on one T4.

## Paying only while busy

Modal bills by the second and can stop the card when idle. That lowers the bill at low load but does not move the crossing point, which is a rate **while the card is on**: at Haiku prices a question may use 2.16 s of T4 time. Two cases:

- **Load concentrated in a few hours.** The card wins in hours above 1,670 questions and can be off in the rest.
- **Sparse questions.** A container stays up 60 s after the last request by default, and at least 2 s ([Modal](https://modal.com/docs/guide/cold-start), read 2026-12-24). An isolated 0.5B question takes 0.62 s, so with the default it is billed for about 60 s (0.009 USD, about 28 times Haiku), and with the 2 s minimum for 2.6 s, still more than Haiku. Starting the container and loading the model add to both.

## Monthly bill

| Questions a day | Vendor at 0.10 / 0.50 | One T4, rented all day |
|---|---|---|
| 1,000 | 10 USD | 389 USD |
| 10,000 | 97 USD | 389 USD |
| 40,000 | 389 USD | 389 USD |

## Processors

Not costed: this repository has no measurement of an answer model on processors alone (the laptop figures in [serving-latency.md](serving-latency.md) and [e2e-real-model.md](e2e-real-model.md) use its graphics card), and a guess would decide nothing.

## What price does not show

From the vendors' own pages, read 2026-12-24.

| | Limits | What happens to the text |
|---|---|---|
| Anthropic ([limits](https://platform.claude.com/docs/en/api/rate-limits), [retention](https://privacy.claude.com/en/articles/7996866-how-long-do-you-store-my-organization-s-data), [training](https://platform.claude.com/docs/en/manage-claude/api-and-data-retention)) | Start tier: 2M uncached input tokens a minute for Haiku 5.5 (about 660 questions), 500 USD a month; a new account may start lower, and sudden growth is limited separately | deleted within 30 days, with exceptions such as flagged content; retained data is not used for training without permission |
| OpenAI ([limits](https://developers.openai.com/api/docs/guides/rate-limits), [data](https://developers.openai.com/api/docs/guides/your-data)) | Build tier: 2M tokens a minute for Luna, 500 USD a month | abuse logs up to 30 days by default; not used for training unless opted in |
| Google, paid tier ([limits](https://ai.google.dev/gemini-api/docs/rate-limits), [terms](https://ai.google.dev/gemini-api/terms)) | Tier 1: 10 USD per 10 minutes, 250 USD billing cap | logged for a limited time against misuse; not used to improve products. **The free tier is used for that, and people may read it** |
| DeepInfra ([limits](https://docs.deepinfra.com/account/rate-limits), [data](https://docs.deepinfra.com/account/data-privacy)) | 200 requests at once per model | not written to disk and not used for training, for the open models |

Each limit is far above a first deployment's load. A monthly cap is different: on Anthropic, reaching it stops all answers until the next month unless the limit is raised, and a retry does not help.

**When the vendor is down.** A refused or overloaded call reaches the app as an exception. The user still gets the citations, then "the model failed; try again"; a stalled stream ends after 30 s. Search and the library keep working. The app does not retry, tell a rate limit from an outage, or switch to a second model (#53, #168). A single card of our own fails the same way, and we would have to repair it.
