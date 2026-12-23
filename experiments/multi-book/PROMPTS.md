# How the questions are written (#460, step 3)

`questions.py` runs between the agents and does everything that must be exact. Agents return
sentence numbers, never copied text. No agent uses the app's search.

| Stage | Model | Sees | Returns |
|---|---|---|---|
| 1. Write from a passage | Sonnet, medium | 60 random passages, style examples | question, short answer, sentence numbers |
| 2. Write without the passage | Sonnet, medium | 100 section titles, style examples | the reader's situation, question |
| 3. Reword (only stage 1) | Sonnet, medium | the question alone, style examples | three wordings |
| 4. Read for answers | Sonnet, medium, three agents | the whole book in parts, all questions | sentence numbers per question |
| 5. Read again | dropped | not run | (see below) |
| 6. Check | Opus, medium | each question's wordings and its marked sentences, nothing else | keep or drop, the wording, the good passages |

## Fixed before writing

- **Share of short questions: 40%**, at most 9 syllables, the rest 10-25. Of 511 admissions questions
  in EduCoQA, 26% have at most 10 syllables (median 14); in arXiv 2609.14579 real questions
  averaged 6.8 words against 15.7 for generated ones. 40% lies between the two and is our own
  judgement: a different share would move the score, so results are also reported by length.
- **Style examples** are real questions on other subjects, never the 62 on the Civil Code. Their
  licences do not clearly allow copying them here, so only their ids are listed. Source:
  `longstnguyen/ViRE` at commit `60ea715`.
  - EduCoQA (admissions; `qid`): 2, 45, 160, 183, 188, 246, 294, 355, 362, 381, 389, 398, 402, 404,
    415, 420
  - ZaloLegalQA (other laws; first 8 characters of `qid`): 0de258fd, 1ce8dfbb, 45bc9045, 7874e855,
    7e6e2966, 82c08e95, 82cb3b90, 83d26846, 89f75927, a3e149b8, b42e20a7, c90b71e5, f4974c7e,
    faa8dcfc
- **Sampling** (seed 460): passages at random, at least 300 characters, no two neighbours. Titles in
  proportion to section size, at most three drafts per title.
- **A passage answers a question** when someone who reads only that passage gets a correct answer to
  what was asked. The same topic, or a hint, is not enough.
  A question with two parts counts as answered when its first or main part is.

## Stage 5 dropped

Owner's decision, 2026-12-23, before the checker ran. In the parts they read, the first readers
marked the source passage of 39 of 39 passage questions without being told it, so they miss little
(0 of 39: at most about 8% at 95% confidence). A second full reading was estimated at 0.7 million
weighted tokens and could only have rescued passage-free questions with no answer. Limit: questions
written from a passage are probably easier to spot than passage-free ones, so a few of those
counted as "no answer found" may have one. `reread` stays in the script.

## Prompts

### 1. Write from a passage

> Write one question per passage that this passage answers, as a person using a search box over the
> book would ask it. Ask about one concrete thing the passage says (who, what, when, where, why, how,
> how many); vary these. The question must stand alone: name what it is about, never "the passage",
> "the text" or "the author says". Prefer something particular to this passage. Today's Vietnamese,
> no hyphens between syllables. `short`: at most 9 syllables, may be a search phrase with no question
> mark. `normal`: 10-25 syllables. Give a short answer and the sentence numbers that hold it.

### 2. Write without the passage

> You see only section titles of a book on Vietnamese customs from 1915. For each, first imagine a
> person today with a real reason to look something up (a wedding or funeral at home, a school essay,
> a novel, a family argument, a trip, plain curiosity) and note that situation in a few words. Then
> write the one question that person would type. Do not guess what the book says and do not aim for
> something it surely answers. Do not open the book or search for it. Not every question may be of the
> form "X là gì". Lengths as above.

### 3. Reword

> For each question write three different wordings that ask for exactly the same thing, as people who
> have not read the book would type it today. Change the words, not the meaning or the kind of
> answer. Keep names. Replace old or bookish words by everyday ones. Add nothing. Stay in the length
> class.

### 4. Read for answers

> Read every part in full. For each question, mark every passage that answers it, wherever it is and
> however it is phrased; old words often name the thing the question asks for in modern ones. Mark a
> passage only if someone reading that passage alone gets a correct answer to what was asked. Give the
> fewest neighbouring sentences that hold the answer. Neighbouring passages overlap: mark both when
> both hold it. Do not use text search; read.

### 6. Check

> For each question decide from the marked sentences alone. `good`: the passages that really answer
> it. Drop the question if none does, if it cannot be understood on its own, or if it is not a
> question a person would ask. `pick`: the wording that keeps the meaning, is answered by the good
> passages, and has the fewest words that only someone who had read the answer would know.
