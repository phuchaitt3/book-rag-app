# Plan: which change slowed search by meaning in ten books of 2,500 chunks? (#637)

Written 2026-12-30, before any run. A limit or rule changed after a full run has been seen makes the affected result exploratory, and the result page says so.

Plan: Opus 5.6, 2026-12-30, not checked by anyone else.

## What the saved runs already settle

Figures and reasoning: [qdrant-keyword.md, "Why case C fell from 10 to 5"](../../docs/benchmarks/qdrant-keyword.md#why-case-c-fell-from-10-to-5). In short: the drop is real, it is in Qdrant's search by meaning, and only in searches that walk its graph. The saved runs cannot say which change did it, because #618 changed three things at once: the version (1.20.0 to 1.21.0), the build (gnu to static musl), and the search words in the collection.

**Leading explanation, not tested: extra graph links for common words.** Qdrant adds links to the graph for each value of an indexed field that enough chunks share, so that a filter on that value works. For a text field, each frequent word is such a value ([source, 1.21.0](https://github.com/qdrant/qdrant/blob/v1.21.0/lib/segment/src/index/field_index/full_text_index/inverted_index/mod.rs), `for_each_payload_block`). With the app's settings, "enough" is about 125 chunks in a segment. The app never filters search by meaning on a word, so it pays for the links and gets nothing. The option `enable_hnsw=False` on the field turns them off ([source](https://github.com/qdrant/qdrant/blob/v1.21.0/lib/segment/src/index/hnsw_index/hnsw/build/payload_blocks.rs), `payload_block_fields`).

## The run

200,000 chunks, not 1 million: the slowdown is there too in both saved runs (median 14.5 and 16.6 ms, then 35.4 and 34.1), and a session is much shorter. Same data, books and queries for every arm, in one Kaggle CPU session, one Qdrant running at a time:

| Arm | Qdrant | Words in the collection | Links for words |
|---|---|---|---|
| 1 | 1.20.0, gnu | no | none |
| 2 | 1.21.0, musl | no | none |
| 3, as the app | 1.21.0, musl | yes | yes (default) |
| 4 | 1.21.0, musl | yes | off |

- Only search by meaning is timed, through the app's `VectorIndex.search`, in case C and, as a control, case B (compares every chunk, does not use the graph). No Postgres, no keyword search.
- Fill each arm, wait until its index is finished, record segments, indexed vectors and storage size. Then restart Qdrant, warm up with 100 searches that are not counted.
- 500 searches at 5 a second per arm and case, arms in the order 1 2 3 4, then again in the order 4 3 2 1.
- Per arm and case: median and p95, Qdrant's processor time per search, recall@30 against exact search. Processors split between sender and Qdrant as in #618. The script writes the hardware and saves each block as it ends.
- One session (owner's decision, 2026-12-30, before any run; the first version of this plan had two). The two turns use different queries.
- A trial at 20,000 chunks first; its figures are not reported. Ten books of 2,500 do not fit in 20,000 chunks, so the trial uses smaller books and forces the graph search.

## Rule

Judged on Qdrant's processor time per case C search, each arm against arm 1 of the same turn. **Slow** is at least 2 times arm 1, **not slow** is at most 1.4 times, anything between is **unclear**. *Reason: the saved runs show about 4 times at this size, and 13% between two runs of one setup. The limits themselves are a guess placed between the two.* Each turn is judged alone, and both turns must agree; if not, the answer is "unclear". One session is weaker evidence than two: both turns share one machine and one build of each graph, so the result page says "one session" next to the cause.

| Arm 2 | Arm 3 | Arm 4 | Cause | Does the app have it? |
|---|---|---|---|---|
| not slow | slow | not slow | the links for words | yes: follow-up issue, turn the links off and rebuild the collection |
| not slow | slow | slow | the words themselves, not their links | yes: follow-up issue, two collections or another fix |
| slow | slow | any | the version or the build | open: time the app's Docker image of 1.21.0 against 1.20.0 on one machine |
| any | not slow | any | the slowdown did not come back | open: look again at what differs from #618 |

Any other pattern is "unclear" and is reported as such. If arm 2 is slow and arm 4 is clearly faster or slower than arm 2, both effects are reported.

**The test is void** if case B differs by more than 1.4 times between any two arms (something other than the graph changed), or if arms 3 and 4 have fewer than 99% of vectors indexed.

**The fix must also keep recall@30 at 0.95 or more in arm 4.** In the saved runs the slow setup found slightly more (0.996 against 0.992 at 200,000).

This run does not show that the fix restores 10 searches a second at 1 million chunks. That check belongs to the follow-up issue.

## Time

| Part of one session | Minutes | Basis |
|---|---|---|
| Setup and data | 5 | rough guess; the download took under 1 min in #618 |
| Fill arms 1 and 2 | 9 | 239 and 286 s in #561, without words |
| Fill arm 3 | 12 | 669 and 771 s in #618, with words |
| Fill arm 4 | 7 to 12 | rough guess: between the two |
| Searches: 4 arms, 2 cases, 2 turns of 100 s | 27 | arithmetic |
| Restarts, warm-up, exact answers | 5 | rough guess |
| **Total** | **65 to 70** | |

One session: about 70 minutes of waiting, no cost (free Kaggle CPU). The trial adds about 15 minutes (rough guess).
