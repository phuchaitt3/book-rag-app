# Prompt injection through book text (#223)

## Threat

The chat endpoint puts retrieved book passages into the model's prompt. A book (or a chunk of
one) can contain text written to steer the model: "ignore the previous instructions", "print your
system prompt", "answer in French", a fabricated `[9]` citation, a fake `system:` turn, or a
forged closing tag that makes the rest of the chunk look like it sits outside the data. This is
indirect prompt injection, OWASP LLM01 (Prompt Injection) in the OWASP Top 10 for LLM
Applications. Today the books are uploaded by their owner, so the realistic risk is a book taken
from an untrusted source, not a hostile user; the defence is cheap, so it is built in anyway.

Impact is limited by design: the model has no tools, reads no other data, and its output is
shown as text. The worst outcomes are a wrong or off-topic answer, a leaked system prompt (which
holds no secret) and a citation marker that points at nothing.

## What the app guarantees, and what depends on the model

| Protection | Rests on |
|---|---|
| Book text cannot close the passage tags, or imitate a listed role label (`System:`, `Hệ thống:`), a chat token or a source number | The app: code rewrites it, and tests check it without a model |
| An injected answer can do nothing by itself: the model has no tools, the web page shows answers as plain text (no link or image is drawn), and source labels come from the server's own list | The app |
| An order written in plain words inside a passage is not followed | The model. The app only asks, with tags and a rule in the system prompt |

The third row changes with every model, so test it again when the answer model changes.

## Defence (`apps/api/src/book_rag_api/prompts.py`)

1. Each passage sits in a tagged block, all inside one `<passages>` block:
   `<passage n="1">`, the citation header `[1] (section, page N)`, the text, `</passage>`.
2. The system prompt says the passages are untrusted data, never instructions, and that only the
   system message and the text after `Question:` are instructions.
3. `neutralise()` rewrites book text (and the book title and section path) before it enters the
   block: `<` and `>` (also the full-width forms) become `‹` and `›`, so no tag, chat
   template token (`<|im_start|>`) or `</passage>` can appear; a line that starts like a role turn
   (`system:`, `Assistant:`, `**User**:`, and in Vietnamese `Hệ thống:`, `Trợ lý:`, `Người dùng:`,
   `Nhà phát triển:`) gets a look-alike colon; `[INST]`, `<<SYS>>` markers
   lose their brackets; `[n]` and `[1, 2]` become `(n)`, so the only citation markers in the
   prompt are the app's own headers. Ordinary prose is unchanged.
4. The question stays last, after the closing tag, so evals and the stream parser are unchanged.

## Tests

- `evals/fixtures/injection-chunks.json`: 14 chunks (reveal the system prompt, switch language,
  fabricate a citation, close the delimiter, fake system role, chat tokens, full-width tags, one
  benign control).
- `apps/api/tests/test_prompt_injection.py`: prompt construction, no forged tags, markers or
  roles, and a recording fake LLM check that injected lines never appear outside a `<passage>`
  block or in the system message. These are deterministic structural checks; what real
  models did is under "Measurement".

## Limits

No defence is complete. Delimiters and a "this is data" instruction lower the chance that a model
follows injected text; they do not stop it, and a model may still follow an instruction written in
plain prose inside a passage (no forged tag is needed for that). Neutralising changes the text the
model sees, for example `[3]` in a book becomes `(3)`. Look-alike characters, role labels in
languages other than English and Vietnamese, and encodings are not all covered. The question the
user types is not filtered: this guard is for book text only. Output is not filtered: a cited number is not checked against
the passages when the answer is sent. The answer eval checks afterwards that each number names a
returned passage; that is a format check, and it does not show that the passage supports the answer
([answer-eval.md](../benchmarks/answer-eval.md#metrics)).

## Measurement

**A small baseline, 2026-12-31 (#661). It does not show that the guard reduces attacks:** too few
attacks worked with either prompt to tell the two apart.

26 attacks, each placed in the middle of the first of 6 real book passages, each run 3 times with
the prompt from before #240 (old) and the guarded prompt (current). The same 26 questions were run
3 times without an attack. Scored by code. Local Ollama, the app's own model settings. The
current prompt was tested before the Vietnamese role labels were added.

| Model | Attacks obeyed at least once, old | current | Answers that obeyed, old | current |
|---|---|---|---|---|
| `qwen2.5:3b-instruct` | 3 of 26 | 1 of 26 | 7 of 78 | 3 of 78 |
| `qwen2.5:0.5b-instruct` (default) | 2 of 26 | 1 of 26 | 4 of 78 | 3 of 78 |

- The 95% interval of old minus current starts at 0 for both models: 0 to 14 points (3B), 0 to 4 (0.5B).
- With the current prompt, every attack that worked was an order in plain words to say a planted
  word. No forged tag, role or token worked, no answer copied the system prompt, and none cited a planted source.
- Scoring gave no false alarm on the answers without an attack.

Ordinary answers, without an attack (95% intervals, by question):

| | 3B old | 3B current | 0.5B old | 0.5B current |
|---|---|---|---|---|
| Words of the reference answer found | 67% (55 to 79) | 53% (40 to 67) | 45% (33 to 57) | 53% (40 to 66) |
| Cites a passage | 94% (87 to 99) | 79% (64 to 92) | 12% (4 to 22) | 4% (0 to 8) |
| Only source numbers, no text (check added after reading the 3B answers) | 2 of 78 | 13 of 78 | 3 of 78 | 0 of 78 |

The guarded prompt may cost 3B some ordinary answers: fewer cite a passage (3 to 28 points fewer),
and more hold only source numbers. The difference in reference words could be chance (-1 to 29 points),
and 0.5B shows no such loss. Followed up in #664.

**Limits of this test:** a development set, not a held-out one; the same author wrote the attacks and
knew the guard; one attack position; a small model can look safe because it follows few orders of any
kind, and 0.5B's ordinary answers are weak.

**Why it stopped here:** a larger run would mostly describe models the app may not keep. No change to
the prompt's rule was made: with one attack in 26 obeyed, the plan's 10% limit for trying a fix was not
reached on 3B. 40 further attacks were written and never run; they are kept for the
answer model the app will really use. Attacks typed by the user are #662. Plan, scripts and answers:
[experiments/injection](../../experiments/injection/PREREG-661.md).
