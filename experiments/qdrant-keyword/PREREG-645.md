# Plan: why is keyword search costly in large chats, and does splitting it fix that? (#645)

Written 2026-12-30, before any run. Nothing below "The run" has been measured.

## What the saved runs already show

**The two #618 runs at 200,000 chunks differ (keyword median 70.7 and 23.9 ms) because Qdrant has a fast and a slow way to do the same search, and where each run's books were stored decided which one it used.**

Qdrant keeps a collection in a few parts (segments) and searches each part by itself. Its code ([1.21.0](https://github.com/qdrant/qdrant/blob/v1.21.0/lib/segment/src/index/field_index/full_text_index/inverted_index/bm25/mod.rs), `score` and `MAX_LISTED_POINTS`) chooses per part:

- **Look up:** if the chosen books have at most 4,999 chunks in this part, it goes straight to those chunks. (Fewer when the query's words are rare: at most the average number of chunks per query word. In a part still being written: 1,500.)
- **Walk:** otherwise it goes through the chunks of the whole part that hold a query word, and checks for each whether its book was chosen.

The limit is fixed in Qdrant's code; no setting changes it.

**Evidence, from saved data** ([books_spread.py](books_spread.py)). In case B, ten books of 1,000 chunks are drawn anew for each search:

| | Run a | Run b |
|---|---|---|
| Books that make a search fast when picked | 2 of 75 | 10 of 75 |
| None of them picked: searches, share slow, median | 1,125, 98.0%, 65 ms | 312, 98.4%, 71 ms |
| At least one picked: searches, share slow, median | 375, 0.5%, 23 ms | 1,188, 1.4%, 23 ms |
| Unseen searches guessed right from the books alone (always the same guess) | 98.2% (76.4%) | 98.2% (76.0%) |

- **It fits the limit.** Assume two large parts share most books about evenly, and the few special books are stored elsewhere. Ten shared books then put about 5,000 chunks in each large part, just over 4,999; nine put 4,500. The searches switch at exactly that step.
- **Case C uses the same ten books in every search,** so one placement decides a whole run. Its 25,000 chunks are far over the limit wherever they share the two large parts (run a). Run b is fast if most of them lie in a small part, where a walk is short.
- **The cost matches a walk over the collection.** Keyword search in run a costs about 0.28 ms of processor time per 1,000 stored chunks at 200,000 (56 ms) and 0.25 at 1 million (249 ms). Run b at 1 million (104 ms) would be a walk over about 40% of the collection. Calculated: Qdrant's time for the whole search minus that of search by meaning.

**Not shown:** the saved runs did not record which part holds which book, so the placement is inferred. That is what step 1 tests.

## The fix to test

**Split:** the app sends several keyword searches in one request, each over books with at most 4,999 chunks together, and merges the results by score. No part can then hold more than 4,999 chosen chunks, wherever the books are stored. Scores stay comparable, because Qdrant takes its word statistics from the whole collection.

- Case C becomes 10 searches (two books of 2,500 are 5,000, one too many), case B becomes 3.
- **What it does not fix:** one book over 4,999 chunks. It still walks.
- Source: Qdrant's code as above. For splitting a search to stay under the limit: own idea, nothing found.

Considered instead:

- **More, smaller parts:** a setting, but every search then visits more parts, and the limit comes back as the library grows.
- **Sparse vectors in place of the text index:** their limit is a setting, but this rebuilds the collection and reopens ADR 0023. Look at it if the split fails.
- **Asking Qdrant to make the limit a setting:** useful later, not something to wait for.

## The run

One Kaggle CPU session, 200,000 chunks, the data and queries of #618, Qdrant 1.21.0 (static build), links for words off as the app now has it. One fill. Only keyword search is timed, through Qdrant's own processor time per search. Sender and Qdrant have separate processors, as in #618.

The collection is searched in two shapes: **as filled** (the parts the app gets), then **merged into one large part**. The second takes the luck of placement away: the number of chosen chunks in the part is then known.

1. **Cause.** Merged shape, today's search, 3, 4, 5 and 6 books of 1,000 chunks. 300 searches each at 5 a second.
2. **Fix.** Today's search against the split: case C in both shapes, case B as filled. 500 searches each at 5 a second. Both ways get the same queries.

Everything runs in two turns, with other queries and the order reversed in turn 2. Before timing: wait until the index is finished, restart, 100 searches not counted. Recorded: hardware, number and size of the parts, each search's time, books and result, and each block as it ends.

A trial at 20,000 chunks comes first, with smaller limits in place of 4,999 for the split. It checks that every step runs; its figures are not reported.

## Rule

Judged on processor time per search. Each turn is judged alone and both must agree; otherwise the answer is "unclear".

**1. Is the 4,999 limit the cause?** Yes, if in the merged shape:

- 5 books cost at least 2 times 4 books, **and**
- 4 against 3 books, and 6 against 5, are each at most 1.5 times.

*Reason: without a limit the cost grows evenly, at most 4/3 from 3 to 4 books. The walk is calculated at about 56 ms, far more than 2 times a look-up. 2 is a guess, the same "slow" as in #637; 1.5 is 4/3 plus the 13% seen between two runs of one setup.*

**2. Does the split fix it?** Yes, if all of these hold:

| Limit | Reason |
|---|---|
| Case C, merged: the split costs at most half of today's search | a smaller gain could be missed at 1 million, where two runs already differ by one rate step |
| Case C, both shapes: the split costs at most 40 ms | 20 searches a second at 1 million allow 100 ms per search; search by meaning takes about 21, which leaves about 79. Half of that is a guess at a safe margin |
| Case B, as filled: the split costs at most 1.4 times today's search | "not slow" in #637; B must not pay for C |
| The same 30 chunks as today's search, equal scores aside, in every search | the split must change cost only |

**What each result leads to**

| Cause | Split | Next |
|---|---|---|
| yes | passes | put the split in the app with a test, then the 1 million run (also for #642) |
| yes | fails | write the reason in #645 and look at sparse vectors; no 1 million run yet |
| no or unclear | any | report it, do not change the app; look again at the saved runs |

**The test is void** if the merged shape does not hold at least 99% of the chunks in one finished part, or if any search fails.

One session is weaker evidence than two: one machine, one fill. The result page says so. It also does not show the rate at 1 million chunks.

## Time

| Part of the session | Minutes | Basis |
|---|---|---|
| Setup and data | 5 | as planned in #637 |
| Search words, made in Postgres | 5 | 304 s in #637 |
| Fill | 6 | 316 s in #637, the same setup |
| Merge into one part | 5 to 15 | rough guess, never done here |
| Cause: 4 sizes, 2 turns of 60 s | 8 | arithmetic |
| Fix: 3 cells, 2 ways, 2 turns of 100 s | 20 | arithmetic |
| Restarts, warm-up, checks | 5 | rough guess |
| **Total** | **55 to 65** | #637 was planned at 65 to 70 and took 61 |

Free Kaggle processors, no cost. The trial adds about 15 minutes (rough guess).

**If it must be shorter:** leaving out case B saves about 7 minutes and loses the check that smaller chats do not get slower. Leaving out turn 2 saves about 14 and loses the only repeat. Neither is advised.
