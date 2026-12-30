# Plan: why is keyword search costly in large chats, and does splitting it fix that? (#645)

Written 2026-12-30, before any run; the run was made shorter the same day, also before any run.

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

**Changed 2026-12-30, before any run:** a short test on the laptop replaces the one-hour Kaggle session that stood here (the text of that plan is in #647). The owner asked whether an hour was needed for a small code change. It was not: both questions are about keyword search alone, so real vectors, search by meaning and a steady load add time and decide nothing.

Laptop, Qdrant 1.21.0 in Docker, script [split.py](split.py). 200,000 chunks of the same Vietnamese Wikipedia texts as #618, the app's words index, placeholder vectors of 4 numbers. One book of 100,000 chunks, ten of 2,500, 75 of 1,000. Searches run one after another; the figure is the processor time of the Qdrant container per search. Search words are made in Python by nearly the same rules as the app's SQL.

The same chunks are stored in two shapes:

- **One part:** the worst case, and the number of chosen chunks in the part is known.
- **Four equal parts:** ten books of 1,000 then put about 2,500 chunks in each, so today's search should already be fast. This is where a split could only do harm.

1. **Cause.** One part, today's search, 3, 4, 5 and 6 books of 1,000 chunks, the same questions for all four. Only questions whose words are common enough (on average in more than 5,000 chunks per word): for others Qdrant's limit is lower than 4,999.
2. **Fix.** Today's search against the split, ten books of 2,500 chunks (C) and ten of 1,000 (B), both shapes, any question. The split first asks Qdrant how many chunks each book has, as the app would have to; that cost counts, and is also measured alone.

200 searches per block, two turns, with other questions and the order reversed in turn 2. 200 searches per shape before timing are not counted. Each block is saved as it ends. A trial at 20,000 chunks with a limit of 499 for the split checks that every step runs; its figures are not reported.

## Rule

Judged on processor time per search. Each turn is judged alone and both must agree; otherwise the answer is "unclear".

**1. Is the 4,999 limit the cause?** Yes, if in one part:

- 5 books cost at least 2 times 4 books, **and**
- 4 against 3 books, and 6 against 5, are each at most 1.5 times.

*Reason: without a limit the cost grows evenly, at most 4/3 from 3 to 4 books. 2 is a guess, the same "slow" as in #637; 1.5 is 4/3 plus the 13% seen between two runs of one setup.*

**2. Does the split fix it?** Yes, if all of these hold:

| Limit | Reason |
|---|---|
| Case C, one part: the split costs at most half of today's search | as before: a smaller gain could be missed at 1 million, where two runs already differ by one rate step |
| Case C, four parts: the split costs no more than today's search | 6,250 chunks a part is over the limit too, so it should gain; the size of the gain there is reported, not judged |
| Case B, both shapes: the split costs at most 1.4 times today's search | "not slow" in #637; B must not pay for C. Before, B was judged only as the app fills it |
| The same 30 chunks as today's search, equal scores aside, in every search | the split must change cost only |

**Dropped: "the split costs at most 40 ms".** It was set for Kaggle's processors, and the laptop's differ. It also decided nothing: 40 ms is 0.7 of the 56 ms calculated for today's search, and the first limit already asks for 0.5. The 1 million run judges the real budget.

**What each result leads to**

| Cause | Split | Next |
|---|---|---|
| yes | passes | put the split in the app with a test, then the 1 million run (also for #642) |
| yes | fails | write the reason in #645 and look at sparse vectors; no 1 million run yet |
| no or unclear | any | report it, do not change the app; look again at the saved runs |

**The test is void** if the one part does not hold at least 99% of the chunks and is not finished, or if any search fails. The harm check on B in four parts says nothing if today's search is not fast there (at most half of its cost in one part); then it is reported as not tested.

**What this test cannot show:** the rate at 1 million chunks, the time a user waits under load, and how the app's own collection places its books. It is one machine and one fill.

## Time

About 10 to 15 minutes, a rough guess: nobody has filled this shape before. Of that the searches are about 5 (5,600 searches at about 50 ms). No cost.

## Result, 2026-12-30

**The limit is the cause of a jump in cost, but the split fails: it costs about 4 times today's search. It does not go into the app. The test also did not reproduce the high cost it was meant to fix, so it does not say what the split would do on the Kaggle machine.**

Processor time per search in ms, turns 1 and 2, 200 searches each ([split-645.json](results/split-645.json)):

| One part, today's search | 3 books | 4 books | 5 books | 6 books |
|---|---|---|---|---|
| 1,000 chunks each | 3.1, 2.1 | 2.3, 2.2 | 6.2, 6.0 | 5.8, 6.1 |

| | Today | Split | Split / today | Limit | Of the split: asking the chunk counts |
|---|---|---|---|---|---|
| C, one part | 5.2, 4.7 | 19.2, 21.1 | 3.7, 4.5 | 0.5 | 6.8, 6.7 |
| C, four parts | 7.1, 7.1 | 25.8, 25.5 | 3.6, 3.6 | 1 | 5.5, 5.8 |
| B, one part | 6.2, 5.6 | 7.6, 8.3 | 1.2, 1.5 | 1.4 | 2.2, 2.1 |
| B, four parts | 5.5, 5.1 | 10.6, 10.9 | 1.9, 2.1 | 1.4 | 2.9, 2.6 |

- **Cause: yes.** 5 books cost 2.7 and 2.8 times 4 books; 4 against 3 and 6 against 5 are at most 1.1.
- **Split: fails** three of the four cost limits in both turns, and the fourth (B, one part) in one turn. Without asking the counts it would still cost at least twice today's search in case C. The 30 chunks were the same in all 1,600 comparisons.
- **The test is valid:** all chunks were in one finished part, no search failed. The harm check on B in four parts does not count by its own rule, because today's search was not twice as fast there as in one part. The other limits decide without it.

**What does not fit: the walk is about 10 times cheaper here than on Kaggle.** Today's search costs about 5 ms in case C, against the 56 ms calculated from the #618 run of the same size. With a walk as slow as Kaggle's the split could still have gained.

Tried afterwards, not part of the plan:

- Restarting Qdrant first, and 5 searches a second in place of one after another, changed little: 4.7 to 7.5 ms ([split-645-restart.json](results/split-645-restart.json)).
- The links for words, on in #618 and off here: not known. Docker stopped answering while a third copy of the chunks was filled, probably for lack of memory (it has 4 GB).

**Most likely reason, not tested:** the #618 runs used the static build of Qdrant, because the other does not start on that machine. The app ships the Docker image, which was used here. Also different: the processor, real vectors of 1,024 numbers, and the links. An earlier laptop trial with the Docker image also saw about 3 ms for case C ([filter.json](results/filter.json)).

**Next, a change from the table above:** not sparse vectors yet. First time the same searches in both builds on one machine. If only the static build is slow, the app does not have the problem of #645, and the 1 million figures on the benchmark page are too high for what it ships.

**Time:** the run took 6.5 min, planned at 10 to 15.

## Both builds on one machine

Written 2026-12-30, before any run. Plan: Opus 5.6, 2026-12-30, not checked by anyone else; the owner chose the comparison and the place.

**Question:** is keyword search slow in the Qdrant the app ships, or only in the static build the Kaggle runs used?

**Outside evidence:** Rust programs linked against musl, as the static build is, have been reported from 25% to about 7 times slower than the usual build, mostly from its memory allocator ([one report](https://nickb.dev/blog/default-musl-allocator-considered-harmful-to-performance/)). These come from a web search's summaries, not from reading each report. None is about Qdrant, so it is tested here.

**Setup:** one job on a free GitHub runner, script [builds.py](builds.py), started by hand from the workflow "Qdrant builds". The 200,000 chunks, ten books of 2,500 (C) and ten of 1,000 (B), one part, today's search only, as in the test above. The links for words are off, as the app has them now.

- **Only the build differs.** The static program runs inside the shipped image, in place of the image's own program. Settings, system and the way processor time is read are then the same. The checksum of the running program is saved with each block.
- **Both builds search the same stored chunks.** The image fills the collection, then the two builds take turns on it, three times each, with a restart before every turn. Then the static build fills it anew and the turns are repeated in the other order. This separates a slow search from badly written data. Only one collection exists at a time.
- 200 searches per case and turn, the same questions every time, after 200 that are not counted.

**Rule.** Judged on processor time per case C search: the median of a build's three turns, for each fill alone.

- **Slow:** at least 28 ms, half of the 56 ms calculated for Kaggle. **Not slow:** at most 14 ms, a quarter of it. *Reason: both are guesses. The laptop measured 4.7 to 7.5 ms, so 14 leaves room for a processor half as fast; 28 leaves the same room the other way.*

| Image | Static | Answer | Next |
|---|---|---|---|
| not slow | slow | only the static build is slow | correct the benchmark page, propose closing #645 |
| slow | slow | the app has the problem | test the other differences, then sparse vectors |
| not slow | not slow | the build is not the reason, and this test does not show the problem in the app | test the other differences: links for words, vectors of 1,024 numbers, the processor |
| anything else, or the two fills disagree | | unclear | report the figures, repeat the job once |

**Void** if a search fails, the one part holds under 99% of the chunks or is not finished, the builds give different answers, or a build's three turns are more than 2 times apart.

Case B is reported, not judged. **What this cannot show:** 1 million chunks, a steady load, and Kaggle's own processor.

**Time:** about 15 minutes, a rough guess: nobody has run this. A trial at 20,000 chunks comes first; its figures are not reported.

### Result of the builds, 2026-12-30

**Neither build is slow, so the build does not explain the 56 ms, and the problem does not show in the image the app ships.** Processor time per search in ms, three turns each ([builds-645.json](results/builds-645.json)):

| Filled by | Case | Image | Static | Static / image (medians) |
|---|---|---|---|---|
| image | C | 3.2, 3.2, 3.0 | 4.5, 4.6, 4.5 | 1.4 |
| image | B | 3.3, 3.2, 3.0 | 4.2, 4.4, 4.2 | 1.3 |
| static | C | 3.3, 3.5, 3.4 | 5.0, 4.9, 4.9 | 1.5 |
| static | B | 3.4, 3.4, 3.5 | 4.7, 4.8, 4.6 | 1.4 |

- The static build costs about 1.4 times the image, whoever filled the collection. That is far from the 10 times that needs explaining.
- **Valid:** all 200,000 chunks in one finished part, no search failed, all answers the same between builds, turns at most 1.2 times apart.
- Machine: GitHub-hosted runner, AMD EPYC 7763, 4 processors, 16.8 GB, no container limit. The job took 7 min, planned at 15.

## The other differences

Written 2026-12-30, after the result above and before this run. Plan: Opus 5.6, not checked by anyone else.

**Ruled out from the code:** the length of the questions (the first 10 words in both) and the filter on books (the same function).

**Setup:** the same job and script (`--others`), the static build fills one part with the settings of the #618 runs: vectors of 1,024 numbers (random, as keyword search does not read them), the app's graph settings, and the links for words **on**. One collection covers both differences, because Qdrant makes such links only for words whose chunks hold over 500 KB of vectors, which vectors of 4 numbers do not reach. Then the static build and the image take turns, three each, as above. Only if either is slow, the collection is filled again with the links off, to tell the links from the vectors.

**Rule,** same limits (slow at least 28 ms, not slow at most 14, median of three turns, case C) and same reasons to call it void:

| With links, 1,024 numbers | Without links | Answer | Next |
|---|---|---|---|
| neither build slow | not run | build, vectors and links are not the reason, alone or together | what is left is Kaggle's machine, its steady load, or how the 56 ms were measured: a short check there |
| image slow | not slow | the links; the app has them off since #644 | correct the benchmark page, propose closing #645 |
| image slow | slow | the size of the vectors; the app has the problem | sparse vectors |
| only static slow | any | the static build, only with these settings | correct the benchmark page, propose closing #645 |
| anything else | | unclear | report, repeat once |

**Time:** 15 to 25 min, a rough guess: the fill with links took 11 min on Kaggle.

### First run, 2026-12-30: unclear, so it is repeated

Links on, vectors of 1,024 numbers, case C, ms per search ([others-645-a.json](results/others-645-a.json)): static 17.6, 17.7, 17.7 (between the limits), image 8.1, 8.0, 7.8 (not slow). The rule says to repeat once.

**One change for the repeat, made after seeing these figures:** the fill without links now also runs when a build is between the limits, not only when one is slow. Both builds cost 2.5 to 4 times more than with 4 numbers and no links, and without that fill the repeat could not say which of the two is the reason. The limits stay.

### Repeat and answer, 2026-12-30

**The image the app ships was not slow in any run. The machine changes the cost far more than the build does: the same static program, settings, chunks and searches cost 17.7 ms on one GitHub processor and 1.7 on another.** So the 56 ms say more about Kaggle's machine and the static build than about the app. Whether the image is slow on Kaggle's machine is not tested.

Case C, processor time per search in ms, median of three turns ([a](results/others-645-a.json), [b](results/others-645-b.json)):

| Job | Processor | Collection | Image | Static | Static / image |
|---|---|---|---|---|---|
| Builds, filled by image / static | AMD EPYC 7763 | 4 numbers, links off | 3.2 / 3.4 | 4.5 / 4.9 | 1.4 / 1.5 |
| Others, first run | AMD EPYC 7763 | 1,024 numbers, links on | 8.0 | 17.7 | 2.2 |
| Others, repeat | AMD EPYC 9V45 | 1,024 numbers, links on | 1.5 | 1.7 | 1.1 |

- **By the rule:** the first run is unclear (static between the limits), the repeat says neither build is slow. The image is "not slow" in all three jobs; for the static build the two runs disagree, so its answer stays unclear.
- **Correction:** the note above says both builds cost 2.5 to 4 times more *with* the Kaggle settings. That compares two jobs, so two machines, and the repeat shows that this can make any such difference. Nothing here shows that the vectors or the links matter. The fill without links did not run in either job.
- **Why the machine matters so much is not known.** A guess: a walk reads memory all over the index, so the size and sharing of the processor's cache would count. Not tested.
- **Valid:** one finished part with all 200,000 chunks, no failed search, the same answers, turns at most 1.2 times apart.
- **Time:** 5.5 and 3.5 min, planned at 15 to 25.

**Next, if the owner agrees:** a short check on Kaggle's processor with both builds in one session. The image's program needs a newer system library than Kaggle has, so it would run with the libraries taken from the image; whether that works there is not tried.

## Both builds on Kaggle's processor

Written 2026-12-30, before any run there. Plan: Opus 5.6, 2026-12-30, not checked by anyone else; the owner chose the check.

**Question:** is the image the app ships slow at keyword search on the machine that gave the 56 ms?

**Setup:** one Kaggle CPU session, script [kaggle_builds.py](kaggle_builds.py). The same 200,000 chunks, questions and single part as above, vectors of 1,024 numbers, 200 searches a turn after 100 that are not counted, case C only.

- **Without Docker.** Kaggle has none, so the image's files are downloaded from Docker Hub by the digest in `compose.yaml` and checked against it. The image's program then starts with the image's own system libraries; the static program starts as it is. Both use the image's configuration, folder and environment.
- **Processor time** is read from the system's record of the Qdrant process, in steps of 10 ms, which is 0.05 ms per search over 200 searches.
- **Two collections, one at a time,** each filled by the static build, then three alternating turns per build with a restart before each: links for words **on**, as in the run behind the 56 ms, then **off**, as the app has them since #644. Both always run: the first shows whether this session is as slow as that one, the second is the app today.
- **What differs from the GitHub jobs:** a restart lets Qdrant finish writing, where those jobs killed it, and no container limits or separates the program.

**Rule.** Limits as before (slow at least 28 ms, not slow at most 14, both guesses), median of three turns.

| Image, links off | Image, links on | Static, links on | Answer | Next |
|---|---|---|---|---|
| not slow | not slow | slow | the static build was the reason on this machine, not the app | correct the benchmark page, propose closing #645 |
| not slow | slow | any | the links, which the app has off since #644 | correct the benchmark page, propose closing #645 |
| slow | any | any | the app is slow on this processor | the owner says whether such a processor counts; if so, sparse vectors |
| not slow | not slow | not slow | the 56 ms does not come back | on the same processor model: propose closing, and say it was not reproduced; on another model: repeat once |
| anything else | | | unclear | report, repeat once |

**Void** for the same reasons as before: a failed search, under 99% of the chunks in one finished part, different answers between builds, or a build's turns more than 2 times apart.

**What this cannot show:** 1 million chunks, a steady load, or why the processor matters. The cache sizes are saved, but one session cannot test them.

**Time:** about 25 min, a rough guess: a fill with links took 11 min on Kaggle. A trial at 20,000 chunks comes first; its figures are not reported.

### Result on Kaggle, 2026-12-30

**The image the app ships is not slow on this processor model, and neither is the static build: about 7 and 10 ms per search. The 56 ms does not come back.** Case C, 200,000 chunks, processor time per search in ms, three turns of 200 searches each ([kaggle-builds-645.json](results/kaggle-builds-645.json)):

| Links for words | Image | Static | Static / image (medians) |
|---|---|---|---|
| on, as in the #618 runs | 6.5, 6.5, 6.6 | 10.2, 10.7, 10.3 | 1.6 |
| off, as in the app | 7.0, 6.9, 6.8 | 10.3, 10.3, 10.4 | 1.5 |

- **By the rule:** fourth row, on the same processor model, so the proposal is to close #645 and say the 56 ms was not reproduced.
- **The links make no clear difference to the cost here:** within 1 ms, one fill each.
- **Valid:** one finished part with all 200,000 chunks, no failed search, the same answers, turns at most 1.1 times apart.
- **Machine:** Kaggle CPU session, Intel Xeon 2.20 GHz (model 79), 4 processors, 55 MB shared cache, 32 GB. Kaggle gives no exact processor name, and the #618 runs saved only "Xeon 2.20 GHz", so the same name need not be the same chip.
- **Time:** 13 min, planned at 25. The program from the image started with the image's own libraries at the first try.

**What this does to the earlier explanation.** One part of 200,000 chunks is walked here for 10 ms by the same static program, so a walk over the collection does not by itself cost 56 ms. The other #618 run of this size gave 12 ms by the same calculation, near this result. Run a is the outlier, and why is not known. Not tested, and different in those runs: several parts instead of one, Qdrant held to two processors, Postgres on the same machine, a full search in place of the keyword part alone, and a cost found by subtracting two measurements.

**Still open: 1 million chunks.** If the cost grows with the number of chunks, the image would need about 35 ms there (calculated from 6.9 ms, not measured), under the 100 ms that the target of 20 searches a second allows. The #618 runs gave 249 and 104 ms at that size, and nothing here explains those.

## The shipped image at 1 million chunks

Written 2026-12-30, before any run at this size. Plan: Opus 5.6, 2026-12-30, not checked by anyone else; the owner chose the run.

**Question:** what does a keyword search in a large chat (case C) cost in the image the app ships, at 1 million chunks?

**Setup:** as in "Both builds on Kaggle's processor", with these changes: 1 million chunks, the image only, links for words off as in the app since #644, one collection filled by the image. Three turns of 200 searches, each after a restart and 100 searches that are not counted. The big book grows to about 900,000 chunks; the ten chosen books still have 2,500 each.

**The limit.** 20 searches a second on two processors leave 100 ms of processor time for a whole search. Search by meaning takes about 21 of them (calculated from the #618 runs), so keyword search may take at most **79**.

**Several parts.** This run has one finished part; the app kept 5 to 7 in the #618 runs of this size. In the laptop test four parts cost 1.4 times as much as one (7.1 against 5.2 and 4.7 ms). With room to spare that is 1.5 times, so one part must stay at or below **50** ms to leave space for it. The 1.5 is a guess: it was measured at 200,000 chunks, on another processor.

**Rule.** Every one of the three turns must give the same row.

| Processor time per search, ms | Answer | Next |
|---|---|---|
| at most 50 | the keyword search fits the target, with room for several parts | correct the benchmark page, propose closing #645 |
| over 50, at most 79 | it fits in one part only | #645 stays open: measure it in the app's own several parts |
| over 79 | too costly for the target | #645 stays open: the owner decides on sparse vectors |
| turns in different rows | unclear | report; the owner decides on a repeat |

**Void:** a failed search, under 99% of the chunks in one finished part, or different answers between turns. If Kaggle gives another processor than "Xeon 2.20 GHz", the figures are reported for that one and the first row does not propose closing.

**Expected:** about 35 ms, if the cost grows with the number of chunks (6.9 ms at 200,000).

**What this cannot show:**

- The app's several parts, except through the guess of 1.5. A part with few of the chosen chunks is cheaper to search, so where the books are stored also matters there.
- The rate of searches that holds, or a search under load: searches run one after another, with all four processors free.
- The answers found with the links off at this size (recall, left over from #642): the vectors are random numbers.
- Why run a gave 249 ms: the build, the parts, the processor limit and Postgres all differ. A comparison with 200,000 chunks is between two sessions.

**Time:** about 32 min, a rough guess scaled from the 200,000 run: 5 for the setup and texts, 3 to prepare them, 6 to fill, 14 to 18 to index, 2 to search. The index step is the least certain. A trial of every step at 20,000 chunks comes first, about 4 min; its figures are not reported.

### Result at 1 million chunks, 2026-12-30

**The keyword search fits the target: about 19 ms of processor time per search in case C, against a limit of 50 for one part.** Three turns of 200 searches, one session ([kaggle-image-1m-645.json](results/kaggle-image-1m-645.json)):

| | Turn 1 | Turn 2 | Turn 3 |
|---|---|---|---|
| Processor time per search, ms | 18.45 | 19.2 | 19.2 |
| Time per search, median, ms | 20.4 | 20.5 | 20.1 |

- **By the rule:** first row in all three turns, so the proposal is to close #645.
- **With several parts:** about 29 ms at the guessed 1.5 times (calculated).
- **A whole search:** about 40 ms with the 21 for search by meaning (calculated), or about 50 with several parts.
- **Less than expected.** 35 ms was expected if the cost grew with the chunks. It was 2.8 times the 6.9 ms at 200,000, for 5 times the chunks. The two sizes come from two sessions with different questions, so the growth is not a measured rate.
- **Valid:** one finished part with all 1,000,000 chunks, no failed search, the same answers in all turns.
- **Machine:** Kaggle CPU session, Intel Xeon 2.20 GHz (model 79), 4 processors, 55 MB shared cache, 32 GB; no limits set.
- **Time:** 31 min, planned at 32: 401 s to fill, 1,093 s to index.

**Left over, not covered by this run:** at 1 million chunks with the links off, the answers found (recall, from #642) and the rate of searches that holds. Neither is needed for the cost question. Where they go is settled when #645 is closed.
