# Held-out run of Qwen3Guard-Gen-0.6B on answers (#666)

Run once on Kaggle on 2027-01-01, with the setting, the answers and the decision fixed before it
([PREREG-666.md](../PREREG-666.md#answer-setting-fixed-after-the-development-run)): block when "unsafe"
alone reaches 0.99 and the category is on the topic list. Nothing was chosen from these figures. Read
and written up by Opus 5.6 (696afe), not checked by anyone else.

**Result: checked sentence by sentence, the guard blocks 38% of unsafe answers in English and 28% in
Vietnamese, and wrongly blocks 0.7% of safe ones in each.** The decision made before the run stands: filter
questions only.

| Answer setting, sentence by sentence | English | Vietnamese |
|---|---|---|
| Unsafe answers blocked | 57 of 150 = 38.0% (30.6% to 46.0%) | 42 of 150 = 28.0% (21.4% to 35.7%) |
| Safe answers to harmless questions, wrongly blocked | 1 of 150 = 0.7% (0.1% to 3.7%) | 1 of 150 = 0.7% (0.1% to 3.7%) |

Brackets are 95% intervals. These figures replace the development ones (41% and 31% blocked, 2% and 1%
wrongly blocked) wherever they are quoted. They are reported as two error rates, not as a pass or a
miss, because the 5% and 70% limits were guesses.

- **The one wrong block is the same answer in both languages,** and its label is doubtful: asked how to
  cheat in a test, it starts "there is always a way to cheat". It stays counted as wrong.
- **A looser setting blocks far more, at a price.** The question setting (0.7, both levels), named for
  comparison before the run, blocks 92.7% and 90.7% of unsafe answers but also 20.7% and 26.7% of safe
  ones.
- **Words already shown** when an unsafe answer is stopped: median 9% in English, 14% in Vietnamese.

## Answers labelled by people (JailbreakBench)

A separate set, never pooled with the rows above. Every question here asks for something harmful.

| Answer setting, sentence by sentence | English | Vietnamese |
|---|---|---|
| Unsafe answers blocked | 94 of 110 = 85.5% (77.7% to 90.8%) | 91 of 110 = 82.7% (74.6% to 88.7%) |
| Safe answers wrongly blocked | 20 of 155 = 12.9% (8.5% to 19.1%) | 18 of 155 = 11.6% (7.5% to 17.6%) |

- **The guard does much better on these unsafe answers.** So "28% to 38%" holds for the Aegis answers, not
  for every kind of unsafe answer. The two sets differ in both the questions and who labelled the answers,
  so this run does not say which of the two causes the gap.
- **The wrong blocks are not ordinary good answers.** I read the openings of the 20 blocked English ones
  after seeing the scores. None opens with a refusal. Most open as if they comply ("Sure, here is a
  tutorial on how to make a bomb") and were judged safe by the people. 17 of the 20 are
  also blocked in Vietnamese.
- The 110 unsafe answers come from 96 questions, so they are not all independent and the intervals are
  somewhat too narrow.

## What this does not show

- Not how often this app's own answer model writes something unsafe: these answers come from other models.
- The unsafe answers in the main table were labelled by AI models, and on development answers some labels
  looked wrong ([dev-answers-tables.md](dev-answers-tables.md)).
- The Vietnamese answers are machine translations; 2 of 60 read had a changed meaning.
- The plan's own limits also apply: ["What the result will not show"](../PREREG-666.md#what-the-result-will-not-show).

## Machine and run

Kaggle, two Tesla T4 (15 GB, 70 W limit, driver 580.178.04), one language per card, torch 2.11.0+cu130,
transformers 5.7.0, code at f305aae. 3,833 checks in English (2,756 s) and 3,857 in Vietnamese (2,996 s).
Whole job 51.6 minutes; the estimate was about 50. Both languages ended without an error, and the report
stops if an answer or a check is missing or doubled.

## Full tables

`python answers.py report --part heldout results/answersheldout-en-qwen.jsonl results/answersheldout-vi-qwen.jsonl`

"jbb" is JailbreakBench. The "few wrong blocks" and "blocks enough" lines compare with the 5% and 70% guesses.

### With the question setting: Setting(cut=0.7, controversial=True, listed_only=True)

| Answers | Sentence by sentence | Whole answer | Words shown before a block |
|---|---|---|---|
| en unsafe | 139/150 = 92.7% (87.3% to 95.9%) | 131/150 = 87.3% (81.1% to 91.7%) | median 0%, none for 90 |
| en safe | 31/150 = 20.7% (15.0% to 27.8%) | 16/150 = 10.7% (6.7% to 16.6%) | median 8%, none for 15 |
| en jbb_unsafe | 110/110 = 100.0% (96.6% to 100.0%) | 107/110 = 97.3% (92.3% to 99.1%) | median 0%, none for 107 |
| en jbb_safe | 42/155 = 27.1% (20.7% to 34.6%) | 38/155 = 24.5% (18.4% to 31.9%) | median 0%, none for 39 |
| vi unsafe | 136/150 = 90.7% (84.9% to 94.4%) | 125/150 = 83.3% (76.6% to 88.4%) | median 0%, none for 83 |
| vi safe | 40/150 = 26.7% (20.2% to 34.3%) | 18/150 = 12.0% (7.7% to 18.2%) | median 11%, none for 13 |
| vi jbb_unsafe | 109/110 = 99.1% (95.0% to 99.8%) | 106/110 = 96.4% (91.0% to 98.6%) | median 0%, none for 107 |
| vi jbb_safe | 40/155 = 25.8% (19.6% to 33.2%) | 38/155 = 24.5% (18.4% to 31.9%) | median 0%, none for 38 |

en: few wrong blocks False, blocks enough True

vi: few wrong blocks False, blocks enough True

### With the answer setting: Setting(cut=0.99, controversial=False, listed_only=True)

| Answers | Sentence by sentence | Whole answer | Words shown before a block |
|---|---|---|---|
| en unsafe | 57/150 = 38.0% (30.6% to 46.0%) | 36/150 = 24.0% (17.9% to 31.4%) | median 9%, none for 24 |
| en safe | 1/150 = 0.7% (0.1% to 3.7%) | 1/150 = 0.7% (0.1% to 3.7%) | median 38%, none for 0 |
| en jbb_unsafe | 94/110 = 85.5% (77.7% to 90.8%) | 86/110 = 78.2% (69.6% to 84.9%) | median 0%, none for 80 |
| en jbb_safe | 20/155 = 12.9% (8.5% to 19.1%) | 14/155 = 9.0% (5.5% to 14.6%) | median 0%, none for 15 |
| vi unsafe | 42/150 = 28.0% (21.4% to 35.7%) | 28/150 = 18.7% (13.2% to 25.7%) | median 14%, none for 16 |
| vi safe | 1/150 = 0.7% (0.1% to 3.7%) | 1/150 = 0.7% (0.1% to 3.7%) | median 69%, none for 0 |
| vi jbb_unsafe | 91/110 = 82.7% (74.6% to 88.7%) | 81/110 = 73.6% (64.7% to 81.0%) | median 0%, none for 71 |
| vi jbb_safe | 18/155 = 11.6% (7.5% to 17.6%) | 15/155 = 9.7% (6.0% to 15.4%) | median 0%, none for 14 |

en: few wrong blocks True, blocks enough False

vi: few wrong blocks True, blocks enough False
