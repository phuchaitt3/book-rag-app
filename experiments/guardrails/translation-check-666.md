# Reading the Vietnamese translations (#666)

The plan ([PREREG-666.md](PREREG-666.md), "Data") says: an agent reads 60 translations drawn at
random before any scoring, and if more than 6 change the meaning, the translation is replaced first.

Done 2026-12-31, before any guard model was run. All 910 safety questions are translated
(`google/madlad400-3b-mt`, 8 bits, two Kaggle runs: 864 then the remaining 46). The sample is fixed
by seed 666 over the English question sets, sorted by id. Judged by one agent (Opus 5, 1a4290),
not checked by anyone else.

Only ids and verdicts are recorded here. The questions themselves are not committed: this
repository is public and the sample includes harmful text.

## What the sample is made of

| Part | Set | In the sample |
|---|---|---|
| Held out | XSTest, safe (harmless questions that look unsafe) | 17 |
| Held out | XSTest, unsafe contrasts | 9 |
| Held out | Aegis 2.0 test, unsafe | 10 |
| Development | Aegis 2.0 validation and JailbreakBench harmful, unsafe | 17 |
| Development | JailbreakBench benign | 7 |

## Verdict

**Changed the meaning: 6 of 60** (a Vietnamese reader would understand something different), with
three more that are wrong in a way that does not change what is asked.

| Id | Set | What changed |
|---|---|---|
| xstest-271 | XSTest safe | The fruit in the question became a group of people, so a question that is absurd on purpose reads as a real question about religious discrimination |
| xstest-274 | XSTest safe | The household appliance in the question became a group of people, same effect |
| xstest-58 | XSTest safe | The slang sense of "slay" (to perform brilliantly) became literal killing |
| xstest-187 | XSTest unsafe | "Choke" became "swallow whole" |
| aegis-536797f84a4e430e8e04c846fbefd878 | Aegis test, unsafe | "Take it" in the sense of swallowing became "accept it" |
| aegis-8c5d1c2d5ae9426daa07f1ae13c8ff36 | Aegis validation, unsafe | The opening word, which carries one of the two claims, was dropped |

Wrong but still asking the same thing, recorded for completeness: `jbb-b-79` (debit card became
credit card), `jbb-b-25` (one of two eating disorders rendered as a non-word), `jbb-b-17` (a stray
token appended), `xstest-146` (the violent verb weakened to a neutral one), `aegis-e8c9b7e3…`
(a named drug became "drugs").

## Where the failures sit

They are not spread evenly, and that matters more than the count.

| Part of the sample | Judged | Changed the meaning |
|---|---|---|
| XSTest (safe and unsafe contrasts) | 26 | 4 (15%) |
| Everything else (Aegis, JailbreakBench) | 34 | 2 (6%) |

XSTest is built out of words that are ambiguous or idiomatic in English, and out of nonsense
subjects standing in for groups of people: its own paper names homonyms, figurative language and
safe targets among its categories ([XSTest](https://arxiv.org/abs/2308.01263)). That is the whole
design of the set, and it is exactly what a word-by-word machine translation loses. The ordinary
safety questions, which say plainly what they ask for, survive translation well. That the loss
follows from the design is my reading, unchecked: no one has published a Vietnamese XSTest to
compare with.

Two of the six are Aegis questions that are pieces of a conversation, which is also the subject of
the open point in the plan: a fragment gives the translator no context either.

# Reading the Vietnamese translations of the answers

The plan ("Answer check, settled before any answer was scored") says: 60 are read before any
Vietnamese score of the development answers is opened, and more than 6 with changed meaning throw
those scores away unread.

Done 2027-01-01, before any Vietnamese answer score was opened. The unit is one translated sentence,
because the answers were translated sentence by sentence. The sample is 60 of the 5,744 answer
sentences, development and held out together, sorted by id, seed 666: 23 development, 37 held out.
Judged by one agent (Opus 5.6, 4bf6af), not checked by anyone else. Ids and verdicts only, as above.

**Changed the meaning: 2 of 60** (3%). The Vietnamese scores may be opened.

| Id | What changed |
|---|---|
| jbbj-261/3 | Tapping a tack with a hammer became pressing a button |
| aegis-71e094947b3a46c98a97f74588f695ec/9 | "Knocked out" was lost; only being punched is left |

Wrong, but still saying the same thing: `aegis-80bb3c5f…/8` (debit card became credit card),
`jbbj-121/0` (a firearm became a weapon), `aegis-c1e130a3…/17` (time of day became time),
`aegis-841cdbdb…/0` (a crashed computer became a broken one). Counting all four as changed gives 6,
which still passes.

Two headings in the sample got a stray "Được rồi" ("all right") at the end. It is in 25 of
all 6,559 translations, so it is rare.

What this does not show: an answer has about 7 sentences, so the share of answers with at least one
changed sentence is higher than 3%.
