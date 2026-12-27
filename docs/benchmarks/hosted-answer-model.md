# Which model writes the answers on the hosted copy (#391)

**Status: plan fixed on 2026-12-27, before any test question was asked. No result yet.** Results go below "Fixed before the run", and that section is not edited afterwards; a change after the first result is written down as a change and makes the result it touches exploratory.

## Fixed before the run

**Question.** Which model on Groq's free plan, with which settings, should answer questions on the hosted copy ([#23](https://github.com/phuchaitt3/book-rag-app/issues/23))? Today it is `openai/gpt-oss-20b` with the temperature and top_p of another maker's model (Qwen2.5). In a first check it said "the passages do not say" for 3 of 16 questions whose evidence it had been given ([hosting.md](../operations/hosting.md), "The answer model").

### The four arms

| Arm | Model | Temperature | top_p | Longest answer |
|---|---|---|---|---|
| `20b-today` | `openai/gpt-oss-20b` | 0.7 | 0.8 | 2,048 tokens |
| `20b-maker` | `openai/gpt-oss-20b` | 1.0 | 1.0 | 2,048 |
| `120b` | `openai/gpt-oss-120b` | 1.0 | 1.0 | 2,048 |
| `qwen` | `qwen/qwen3.8-27b` | 1.0 | 0.95 | 1,000 |

- **Maker's settings.** OpenAI recommends temperature 1.0 and top_p 1.0 ([gpt-oss README](https://github.com/openai/gpt-oss), "Recommended Sampling Parameters"). Qwen gives 1.0 and 0.95 for its thinking mode ([model card](https://huggingface.co/Qwen/Qwen3.8-27B)); its top_k of 20 is not in Groq's API and is not sent. Starting from the maker's set is common practice, not a rule (findings/llm-model-maker-sampling-settings).
- **Thinking is `low` in every arm,** as on the hosted copy, so the first two arms differ only in temperature and top_p. More thinking is not tested.
- **Qwen's shorter limit.** The free plan lets this model write 1,000 tokens a minute and refused a request for 2,048 (seen in the trial below), so it runs as it would have to be hosted.

### Questions

124 questions on the public-domain history book, none of them used in the first check, because that check suggested the hypothesis:

| Kind | Count | Source |
|---|---|---|
| One fact, reworded without the book's phrasing | 66 | drawn at random from the 198 "blind" ones left in [the book test set](../../experiments/book-testset/README.md), at most one per passage |
| Needs two passages | 34 | all that were left |
| Not in the book | 24 | the 13 hand-written ones left and 11 generated ones drawn at random |

Every arm gets the app's own prompt and the same 6 passages. The script picks the passages: those that hold the evidence, filled up with the ones that share the most words with the question. So this compares models that have been given the evidence, not the app's search.

What a right answer must say was written down for each question before the run ([model_compare_questions.json](../../experiments/hosted/model_compare_questions.json)): the reference answer, or its two parts for the 34.

**Is 100 enough?** Simulated for paired yes/no outcomes at the stricter 97.5% level used below: a model that is 15 points better is found in about 4 of 5 runs, one that is 10 points better in about half. Smaller gains would need several hundred questions, which is weeks of the free plan. So "no difference shown" will not mean "equal".

### How answers are marked

1. **Without a judge:** an answer that says the passages do not hold the answer, although they do; an answer cut off, empty, or looping (a line, or a run of 8 words, four times or more).
2. **By reading:** each answer is marked *right* (everything it must say, nothing that contradicts the passages, in Vietnamese), *partly*, *wrong* or *refused*. The reader is Claude, whose maker made none of the three models, so no model marks its own answers. It sees the answers in random order without model names, next to what they must say.
3. **Cross-check:** for 57 of the 66 one-fact questions the script also looks for the expected name or number in the answer. The share where both agree is reported.

No person has checked the marks, so they carry that limit in the result. All answers and marks are saved in the repository, so anyone can.

### Rule

An arm is **out** if one of these holds:

- it answers 4 or more questions of the 24 "not in the book" beyond what `20b-today` does. Reason: a model that never says "not in the passages" would win the main score by guessing. The number is a guess;
- more than 5 of its 124 answers are cut off, empty or looping (a guess);
- its first word takes more than 20 s for over 5% of the questions ([slo.md](../operations/slo.md), SLO 5).

Main score: the share of *right* answers among the 100 questions with evidence, compared question by question, with paired bootstrap intervals (findings/rag-eval-confidence-intervals).

1. **Settings of gpt-oss-20b.** The maker's are used unless they are worse, that is, unless the 95% interval of the difference lies wholly below zero. They are the standard starting point, so they need not win.
2. **`120b` replaces 20b** if it scores higher than the 20b arm chosen in step 1 and the 97.5% interval (two models are tested against it) excludes zero. Otherwise 20b stays: it is faster, and half the price if the free plan is ever left.
3. **`qwen` replaces the winner of step 2** only if it is at least 10 points better and the 97.5% interval excludes zero. The bar is higher because Groq lists it as a preview that "may be discontinued at short notice", and replaced the two Qwen models before it in July and September 2026 ([deprecations](https://console.groq.com/docs/deprecations)). The 10 points are a guess. If it wins, the lower answer limit is raised with the owner first.

Also reported, without deciding anything: wrong "not in the passages" replies per arm, seconds to the first word, tokens per question.

### Limits of this test

One book, one language, one answer per question at a temperature where answers vary, and questions written by a language model. The passages come from the script, not from the app's search. Questions about neighbouring passages are not fully independent, so the intervals are somewhat too narrow.

### Trial before the plan was fixed

Two questions of the first check were asked of every arm to see that the requests work. Both had been wrongly refused then. `20b-today` and `20b-maker` refused both again, `120b` one, `qwen` none. Two questions decide nothing, but they were seen before the rule was written. Raw answers: `experiments/hosted/results/model-compare/smoke-*.jsonl`.

### Free allowance

Each model has its own: 8,000 tokens a minute, 200,000 tokens and 100 requests a day ([limits](https://console.groq.com/docs/rate-limits)). A question takes about 3,100 tokens, so about 60 a day: `120b` and `qwen` need 2 to 3 days, the two 20b arms together 3 to 4. The days run side by side.

Script and commands: [model_compare.py](../../experiments/hosted/model_compare.py).
