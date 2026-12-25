# Chunk overlap on real books: how often it is missing

Issues #414 (chunks without overlap) and #412 (chunks that only repeat). Counted 2026-12-24 with [count.py](../../experiments/chunk-overlap/count.py); raw figures before and after the #412 fix are beside it. It counts chunks. It measures no retrieval.

**Result.** With the app's settings (at most 1,200 characters, 150 of overlap), **504 of 1,718 boundaries (29%)** between neighbouring chunks of one section share no text (six books, n=1,718 boundaries). The rule stays: #417 tested the alternative and found no gain (below).

## Why it happens

A chunk repeats only whole sentences of the one before, and only if they fit in 150 characters. At the boundaries without overlap, the last sentence had a median length of 176 to 262 characters, depending on the book, so nothing was repeated. An answer that needs that sentence together with the next one is then whole in neither chunk.

## Figures

Every boundary of each book is counted (n=1,718 in all), so there is no sampling interval.

| Book | Chunks | Boundaries inside a section | Without overlap | Of these, last sentence fits beside the next |
|---|---|---|---|---|
| History (`vsl.pdf`) | 390 | 355 | 89 (25%) | 84 |
| Customs, 1915 (`customs.pdf`) | 551 | 449 | 110 (24%) | 110 |
| `ip.pdf` | 557 | 473 | 203 (43%) | 201 |
| Law (`law.pdf`) | 818 | 34 | 12 (35%) | 11 |
| Novel (`novel.pdf`) | 163 | 136 | 8 (6%) | 8 |
| Textbook (`textbook-vi.pdf`) | 518 | 271 | 82 (30%) | 79 |
| **All six** | 2,997 | 1,718 | **504 (29%)** | 493 (98%) |

The proofread transcription of the history book, which the retrieval test set uses, gives 70 of 330 (21%).

## Decision

**Result of #417 (2026-12-25): the rule stays.** "Always repeat" gives -1.4 points [-4.8, 1.9] on 208 single-sentence questions. 40 unchecked questions that need several chunks hint at a gain, which is a reason to test again, not a result: [retrieval-settings.md](retrieval-settings.md#chunk-size-and-overlap).

The decision before that test, 2026-12-24: **keep the rule for now, and test "always repeat at least the last sentence when it fits beside the next one" in #417.** That rule would reach 493 of the 504 boundaries.

- **Why not change it now:** no test here can show a gain. The checked questions are each answered by one sentence, so they cannot fail because two sentences were separated. A change also makes every stored book differ from a new upload until it is ingested again.
- **Why #417:** it tunes chunk size and overlap together, and each changes the effect of the other.
- **Considered:** a larger overlap limit. It repeats more text at every boundary, not only where nothing is shared.
- **This is a judgement**, not a measured result. Questions whose answer spans two neighbouring sentences, with worse results at these boundaries, would change it.

## The chunk that only repeats (#412)

When the repeated sentences and the next sentence did not fit in one chunk together, the app emitted the repeated sentences alone as a chunk. It was rare: 2 of 2,999 chunks in the six books, both in the history book. The chunker now repeats less in that case, and the count is 0. Books already stored keep theirs until they are ingested again.

## Limits

- Six Vietnamese books, none chosen at random.
- Sentences are split on `.`, `!`, `?` and `…`, as the app does; text with other separators, such as lists, counts as long sentences.
