# A better answer model for rare local use (#287)

2026-12-27. **A screen, not a measurement of answer quality**: 12 questions about one short English book, marked by the agent that ran them (Claude). It is enough to drop models that clearly fail, not to quote a success rate.

**Result.** `qwen3:4b-instruct` fits on a 6 GB graphics card next to the embedder and answered 10 of 12 questions right and 2 half right; the default `qwen2.5:0.5b-instruct` got 5 right and 1 half right. **On the laptop it is too slow**: about 10 s to the first word in its everyday mode and about 8 s at full speed, against a rule of about 5 s. **On the PC, speed at full clock is still open**: the card was stuck in a power-saving state during the runs of the newer models ("Speed" below).

## Is the search or the writing at fault?

Mostly the writing. For 7 of the 8 questions of the first try (#287), the passages the app sent held the answer. For the eighth ("What did the Duchess's baby turn into?") they only hint at it (grunting, a snout), so "a pig" and "the passages do not say" both count as right here.

## Answers

The same prompts went to every model: the app's own search (6 passages, reranker off) and prompt, about 2,000 tokens each. The 12 are those 8, two of them again in Vietnamese, and two the book does not answer. The app itself refused three of the 12 before any model saw them (both Vietnamese ones and one of the two without an answer); the models got the passages of a sister question instead.

| Model | Right | Half | Wrong | Graphics memory of model + embedder |
|---|---|---|---|---|
| `qwen2.5:0.5b-instruct` (default) | 5 | 1 | 6 | 0.6 + 0.7 GB |
| `qwen2.5:3b-instruct`, round 1 / 2 | 6 / 7 | 0 / 0 | 6 / 5 | 2.4 + 0.7 GB |
| `ministral-3:3b` | 9 | 2 | 1 | 3.2 + 0.7 GB |
| `qwen3.5:4b`, thinking off | 10 | 1 | 1 | 3.3 + 0.7 GB |
| **`qwen3:4b-instruct`** | **10** | 2 | 0 | 3.8 + 0.7 GB (3.2 with half the context) |

- `qwen2.5:3b-instruct` copied out whole passages instead of answering, and turned the baby into the Cheshire cat. It is not the way up from 0.5B.
- `qwen3.5:4b` told the reader the question about the bottle rests on a misunderstanding.
- `qwen3:4b-instruct` marked the same in two more rounds with half the context (4,096 tokens).
- Settings: each maker's sampling values, not the 0.5B values the app sends to every Ollama model. With the app's values (a repetition penalty of 1.1) `qwen3:4b-instruct` was marked the same on the laptop: 10 right, 2 half right in one round, as with its own values.

## Speed

PC: GTX 1060 6 GB, driver 581.80, 120 W limit, Intel i3-8100, 15.9 GB of memory, Ollama 0.40.17 in Docker. Medians of the questions after the first; each includes embedding the question, not the search.

| Model | Card | First word | Whole answer | Tokens a second |
|---|---|---|---|---|
| `qwen2.5:3b-instruct`, 21:35 | full speed, as far as known | 2.5 s | 4.0 s | 28 |
| `qwen2.5:3b-instruct`, 22:09 | slowed | 6.5 s | 10.2 s | 10 |
| `qwen3:4b-instruct` | slowed | 9.0 s | 12.4 s | 8 |
| `qwen3.5:4b` | slowed | 9.9 s | 22.8 s | 7 |
| `ministral-3:3b` | slowed | 8.1 s | 14.3 s | 9.5 |

The same 3B model ran 2.6 times slower the second time. Checked after the runs, under full load: 708 of 1,961 MHz and 25 of 120 W, state P5, 57 °C, no heat or power limit reported. Why is not known; unloading the models did not end it. By the same factor `qwen3:4b-instruct` would need about 3.5 s to the first word at full speed: **an estimate, not measured**. The clock was not recorded during the runs, so "slowed" is concluded from the 3B pair. The first question after a start also loads the model: 15 to 28 s.

Half the context saved 0.6 GB and no time.

### Laptop (2026-12-28)

GTX 1660 Ti 6 GB, driver 616.92, Intel i7-9750H, 16 GB of memory (Docker limited to 4 GB), Ollama 0.40.17 in Docker, the same 12 prompts. Medians of the questions after the first. Night mode, the laptop's everyday mode, holds the graphics clock at 1,350 MHz at most, with processor turbo off.

| `qwen3:4b-instruct` | Clock under load | First word | Whole answer | Tokens a second |
|---|---|---|---|---|
| night mode, its own values | 1,350 MHz | 10.1 s | 10.6 s | 49 |
| night mode, the app's values | 1,350 MHz | 9.9 s | 11.1 s | 43 |
| full speed, one trial round | about 1,910 MHz | 8.2 s | 9.6 s | 60 |

- The full-speed row is a trial round whose result file was not kept.
- **The wait is the reading, not the writing.** The card reads the roughly 2,000 tokens of prompt at about 205 a second (about 250 at full speed), on every question and with or without the embedder in use, while it is fully busy and in its top power state. So a higher clock cannot bring it to 5 s.
- **Likely cause:** Ollama's log warns that this card "will have suboptimal performance due to a lack of tensor cores" and suggests a special build. That this explains the whole gap is an inference; no such build was tried. The PC's GTX 1060 is of an older generation that the warning does not name, so this result does not predict the PC's speed.
- The last question took 0.2 s because it shares its passages with the one before: Ollama had already read them.
- Other programs used 8% of the processors on average during the two night-mode rounds.

## Free hosted services

From the services' own pages, read on 2026-12-27.

| Service | Free without paying? | Allowance | Uses the text for training? |
|---|---|---|---|
| [Groq](https://console.groq.com/docs/rate-limits) | yes | 100 requests and 200,000 tokens a day per model; about 65 questions ([hosting.md](../operations/hosting.md)) | no ([agreement](https://console.groq.com/docs/legal/services-agreement)); [not kept by default](https://console.groq.com/docs/your-data) |
| [Cloudflare Workers AI](https://developers.cloudflare.com/workers-ai/platform/pricing/) | yes | 10,000 "neurons" a day; about 170 questions with `gpt-oss-20b` (calculated: 3,014 tokens in, 116 out) | no ([data usage](https://developers.cloudflare.com/workers-ai/platform/data-usage/)) |
| [OpenRouter](https://openrouter.ai/docs/faq), free models | yes | 50 requests a day | depends on who runs the model; [a setting](https://openrouter.ai/docs/guides/privacy/provider-logging) excludes those that train |
| [Gemini](https://ai.google.dev/gemini-api/terms) | yes | not read | yes: ruled out by [ADR 0013](../adr/0013-hosted-answer-model-first.md) |
| [Cerebras](https://inference-docs.cerebras.ai/support/rate-limits) | no: 5 USD for 30 days, needs a payment method | | |
| [Mistral](https://docs.mistral.ai/admin/billing-usage/usage-limits) | no: the free plan has no API use | | |
| [Ollama cloud](https://ollama.com/pricing), [Hugging Face](https://huggingface.co/docs/inference-providers/pricing) | no: paid per use | | |
| [GitHub Models](https://docs.github.com/en/github-models) | closed on 2026-07-30 | | |

No hosted model answered these 12 questions. Groq's was fast in an earlier check (0.95 s to the first word) but said "the passages do not say" for 3 of 16 questions whose evidence it had; [#391](https://github.com/phuchaitt3/book-rag-app/issues/391) measures that. Cloudflare's answer models were never tried with the app.

## Proposal (the owner decides)

Use `qwen3:4b-instruct` for local use on a machine with a 6 GB graphics card, and keep a hosted model as an option with the user's own key.

- **Why local first:** no account, no daily limit, book text stays on the machine, and nothing is taken from the Groq allowance the hosted copy and #391 use.
- **Why keep hosted as an option:** a machine without a graphics card. The 0.5B model stays the only small choice there.
- **Not on the laptop as it is:** it misses the 5 s rule there at any clock ("Laptop" above). Fewer or shorter passages would shorten the wait; their effect on the answers is not measured.
- **What would change it:** the first word taking over about 5 s at full speed (a judgement), or #391 showing a hosted model clearly better.
- **Does not fit:** with the reranker (about 3.2 GB) on the same 6 GB card.

## Found on the way

- `compose.yaml` does not pass `LLM_API_KEY`, `LLM_REASONING_EFFORT` or `LLM_MAX_TOKENS` to the API, so the local stack cannot use a hosted model yet.
- The Ollama adapter cannot turn thinking off, so `qwen3.5` and `gemma4` would think first. `qwen3:4b-instruct` does not think and needs no change.
- Without the reranker, a question in another language than the book is refused before the model sees it: with no shared word only one of the two searches finds passages, which scores at most 1/61 = 0.016, under the cut-off of 0.0299.

## Reproduce

[trial.py](../../experiments/local-model/trial.py), [questions](../../experiments/local-model/questions.json) with what a right answer must say, [all answers](../../experiments/local-model/results/). The book: *Alice's Adventures in Wonderland* (Project Gutenberg text as a 58-page PDF, 144 passages).
