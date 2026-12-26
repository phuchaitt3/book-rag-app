# How the questions are written (#460, step 3)

`questions.py` runs between the agents and does everything that must be exact. Agents return
sentence numbers, never copied text. No agent uses the app's search.

| Stage | Model | Sees | Returns |
|---|---|---|---|
| 1. Write from a passage | Sonnet, medium | 60 random passages, style examples | question, short answer, sentence numbers |
| 2. Write without the passage | Sonnet, medium | 100 section titles (novel: 40 lines), style examples | the reader's situation, question |
| 3. Reword (only stage 1) | Sonnet, medium | the question alone, style examples | three wordings |
| 4. Read for answers | Sonnet, medium, three agents | the whole book in parts, all questions | sentence numbers per question |
| 5. Read again | dropped | not run | (see below) |
| 6. Check | Opus, medium | each question's wordings and its marked sentences with a little context, nothing else | keep or drop, the wording or a rewritten question, the good passages |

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
  (Until 2026-12-26 a question with two parts counted as answered when its first part was; now no
  question may have two parts, see "Stricter rules".)

## Stricter rules, after a sample of the first book

Owner's decision, 2026-12-23; written down 2026-12-26. The owner read 10 random customs questions
that the checker had passed, and 5 had a flaw: two asked two things and only one was answered, one
did not say which religion it meant, one had a marked passage about something else, one was
awkwardly worded. The first checker could only pick one of the given wordings, so it had no way to
repair a question.

**The rules changed after looking at a sample of questions, but before any search was run.** No
score could have influenced them. For the customs book they were applied by a second check of the
144 kept questions; its verdicts are in `drafts/customs/checked.jsonl`, the first ones in
`drafts/customs/checked-first.jsonl`. For the other books they apply from stage 1.

Writing (stages 1 to 3) and checking (stage 6) use the same four rules:

1. **One thing per question.** When half of a question is unanswered, nobody can say whether the
   search did well. A list ("gồm những lễ vật gì") is one thing; "what and by whom" is two.
2. **The subject is named.** One search covers one book here but the question must make sense to
   someone who does not know which: which religion, which ceremony, which method.
3. **Every marked passage answers.** A passage on a neighbouring subject would count as a hit when
   the search found nothing useful.
4. **Natural wording.** A question nobody would type measures the wrong thing.

The checker may now rewrite, but only to narrow or reword. The readers looked for answers to the
original question, so a wider or different one could have answers that nobody marked. `build` refuses
a rewritten question that is a string of the book, as it does for the drafts. Considered and not
done: having the readers read the book again for the rewritten questions (about 0.7 million weighted
tokens). Narrowing adds no answers, with one exception: until now the readers judged a two-part
question by its first part, so when the second part is kept, look for passages they passed over.
That was done by hand for the customs questions cut this way and found one passage
(`drafts/customs/read-fixes.jsonl`).

Result for the customs book: 143 of 144 questions kept, 47 of them changed (25 asked two things, 17
wording, 5 did not name their subject or were broader than their passage), 1 dropped, 6 passages
removed and 1 added. In 10 questions both halves were answered and the first was still kept, because
of rule 1. The chat that ran the check read the evidence of all 47 changed questions and
corrected 4 verdicts (marked `"by": "chat"`). The counts rest on one checker's judgement.

## The novel

Fixed 2026-12-26, before any question on the novel was written. *Tắt đèn* has 163 passages and 27
chapters that are only numbered, so there are no titles to write from.

- **Questions without the passage: 40.** The writer sees `topics-novel.txt`: eight lines such as a
  back cover gives (place, family, main people, main turns of the story, no outcome), at most five
  questions per line. The cap does what "three per title" does elsewhere: more questions on one line
  would be the same question again. 100, the number for the customs book, would be 12 per line and
  more than one for every two passages. Fewer than 40 would leave too few to report apart from the
  passage questions; at 40 the uncertainty is already about 15 points either way at 95%. The number is
  our judgement, not a measurement.
- **These questions are less blind** than those of the other books. The lines tell part of the plot,
  and the novel is taught in school, so the writing model probably knows it. The lines were written
  from general knowledge and a web summary, by a chat that had seen four passages of the book.
- **Questions from a passage: 60**, as for every book. That is more than one passage in three.
- **The subject of a question about a novel is a person and a moment.** "Vì sao chị Dậu khóc?" has many
  answers in the book; the question must say enough to mean one of them. The novel's own title is not
  required: it is not in the passages, and one search covers one book.
- **Pronouns.** A passage may say "chị ta" or "nó" where the question has a name. It counts when
  nothing in the passage points to someone else.
- **The checker sees some context** (all books from here on): 200 characters of the same passage before
  the marked sentences and 100 after, because a line of dialogue does not say who speaks. The app
  returns whole passages, so this is still less than a user gets.

Result: 96 of 100 questions kept (59 from a passage, 37 without), 34 of them short. 2 had no answer,
2 were dropped. The checker used one of the given wordings for 70 and rewrote 26: in 17 the subject
or moment was open, 6 wording, 2 asked two things, 1 was too broad. It removed 62 of 247 marked
passages, mostly the same person in another scene. The chat read every verdict against the marked
sentences and changed 5 (`"by": "chat"` in `drafts/novel/checked.jsonl`).

- Limits: the writer of the passage-free questions said that it knew the novel and that f010, f019, f023
  and f033 may lean on that. Three pairs ask nearly the same (p59 and f036, p26 and f026, p18 and
  f015), one from each kind; they count twice when the two kinds are added up.
- The two first-stage readers had half the book each. Without being told, they marked the source
  passage of all 60 passage questions, but for p03 not the sentences the writer had used: the writer
  had mistaken who was speaking.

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
> Ask one thing only: never join two questions with "và" or a comma. Name the subject fully: which
> religion, ceremony, game or method, so that someone who does not know the book understands it.
> Read the question aloud: would a person today really type it?

For the novel, "which religion, ceremony, game or method" becomes: "which person, by name or by role
('lý trưởng', 'vợ Nghị Quế'), and which moment, when that person does the same thing more than once."

### 2. Write without the passage

> You see only section titles of {the book in a few words, e.g. "a book on Vietnamese customs from
> 1915"}. For each, first imagine a
> person today with a real reason to look something up (a wedding or funeral at home, a school essay,
> a novel, a family argument, a trip, plain curiosity) and note that situation in a few words. Then
> write the one question that person would type. Do not guess what the book says and do not aim for
> something it surely answers. Do not open the book or search for it. Not every question may be of the
> form "X là gì". Lengths as above. Ask one thing only: never join two questions with "và" or a
> comma. Name the subject fully (which religion, ceremony, game or method); the title is not shown
> with the question. Read the question aloud: would a person today really type it?

For the novel: "You see only a few lines about the novel, as on a back cover. Each line comes five
times: write five questions about different things. If you know the novel, do not use what you know
beyond these lines", and the subject is a person and a moment, as in prompt 1.

### 3. Reword

> For each question write three different wordings that ask for exactly the same thing, as people who
> have not read the book would type it today. Change the words, not the meaning or the kind of
> answer. Keep names. Replace old or bookish words by everyday ones. Add nothing. Stay in the length
> class. Keep the subject named and the question about one thing. Avoid stiff, translated-sounding
> wording.

### 4. Read for answers

> Read every part in full. For each question, mark every passage that answers it, wherever it is and
> however it is phrased; old words often name the thing the question asks for in modern ones. Mark a
> passage only if someone reading that passage alone gets a correct answer to what was asked. Give the
> fewest neighbouring sentences that hold the answer. Neighbouring passages overlap: mark both when
> both hold it. Do not use text search; read.

### 6. Check

> Judge each question from scratch, from its wordings and marked sentences alone, but do not change
> a question that breaks no rule.
>
> 1. One thing per question. Cut a question that asks two things to the half that every good passage
>    answers; if both are answered, keep the first. A question for one list asks one thing.
> 2. The subject is named. Someone who does not know which book is searched must understand which
>    religion, ceremony, game or method is meant (in the novel: which person and which moment). No
>    padding when it is already clear.
> 3. Every marked passage must answer. Judge each by itself against the final question. The same
>    topic, a hint, or an answer to a neighbouring question is not enough; leave it out of `good`.
> 4. Natural wording. Fix stiff, translated-sounding, garbled or ambiguous wording, and words only
>    someone who had read the answer would know. Short search phrases are natural.
>
> First choice: `pick` the best given wording. Otherwise `rewrite` it. A rewrite may only narrow or
> reword, never ask something the original did not. Do not put the answer in the question or copy a
> phrase of the passage. Stay in the length class when that is natural. Drop the question if no
> passage answers it even then, or if nobody would ask it. `why`: at most 20 words.

The marked sentences stand between `>>` and `<<`, with a little of the same passage around them.
Judge what the passage tells, with that context.

The second check of the customs book also saw which wording had been chosen, and was told to keep it
unless a rule was broken, so that the changes count the flaws.
