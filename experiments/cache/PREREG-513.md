# What should the app cache, and where? Rules written before any run (#513)

Written 2026-12-24 on commit `b450cac`, before any timing or similarity was measured. Plan: Claude Opus 5.6, 2026-12-24, not checked. A rule changed after a result is seen makes that result exploratory, and the page will say so.

## Question

Which of these saves enough to be worth its risk: question vectors, search results, whole answers for the same wording, whole answers for similar wording? And where does it live: process memory, Postgres or Redis? The baseline is no cache, which is what the app does today.

Nobody knows how often real questions repeat, so the result is **the repeat rate from which each cache pays**, not a claimed hit rate.

**Repeat rate:** the share of requests that ask a question asked before by the same owner, over the same books, with none of those books indexed again in between.

## Targets

| Rule | Value | Why |
|---|---|---|
| A cache **pays** at a repeat rate when it cuts the mean time to the first answer token by at least | 5% **and** 100 ms (was 10%, see "Changed before the first run") | 100 ms is about the smallest delay people notice; 5% is a guess |
| A cache is **built now** when it pays at a repeat rate of | 10% or less | a guess: there is no traffic. Above that, the ADR names the rate as the trigger; the cache is not rejected |
| Similar wording: wrong answers among different questions, at the chosen cut-off | at most 1% seen, and the upper end of the 95% interval at most 5% | a confident wrong answer is worse than a slow right one; the app now wrongly refuses 4.8%. Judgement, not a standard |
| Similar wording: same-meaning questions recognised at that cut-off | at least 50% | below that, plain same-wording matching gives most of the gain without the risk; a guess |
| Store: one read, p95 | at most 10 ms | a tenth of the smallest saving that counts |

**Median and p95 are reported but decide nothing.** Below a 50% repeat rate most requests are still misses, so the median hardly moves, and p95 moves only above 95%. The mean, and the seconds of model work saved, show the gain.

## Runs

1. **Time per step, no cache.** The 208 `blind` questions of `experiments/book-testset/questions.jsonl`, one at a time, warm, on the real book: embed the question (bge-m3), search, rerank (bge-reranker-v2-m3, depth 20), first token and whole answer (`qwen2.5:0.5b-instruct`, the model the app ships with). Reranker off (the default) and on. Each question's times are saved.
2. **Time and memory per store.** Read, write and miss for process memory, Postgres and Redis, with entries of the real size for each option: at least 1,000 operations each with 10,000 entries stored. Bytes per entry come from the store's own count.
3. **Traffic.** 1,000 requests at repeat rates of 0, 10, 30 and 50%, seed 513, repeats drawn from earlier questions. Times are **computed** from runs 1 and 2: a hit costs the read plus the steps left, a miss costs every step plus the read and the write. The page says they are computed.
4. **Check of the computation.** One real replay of 200 requests at 30% with the search-result cache in Redis and the reranker on. If its mean differs from the computed one by more than 10%, the computed table is not used and the replays are run for real.
5. **Similar wording.** Similarity of bge-m3 question vectors, cut-offs 0.80 to 0.99 in steps of 0.01.
   - *Same meaning:* each `blind` question against its `seen` partner (208 pairs).
   - *Different, ordinary:* each `blind` question against its nearest `seen` question other than its partner (208). If a neighbour turns out to ask the same thing, it is listed and left out, decided from the texts without looking at the similarity.
   - *Different, hard:* 104 or more questions made by changing one detail (person, reign, place, year) of a test question so that the answer changes. The set has only one question per passage, so the "different questions about the same passage" of the issue do not exist in it. These are written before any similarity is computed, and are written by a model.
   - *Choice:* the lowest cut-off that meets the 1% on half the source questions (split by a hash of `source_id`); both error rates are reported on the other half, with Wilson 95% intervals. The hard set must pass by itself, not only averaged with the ordinary one.

## Safety rules, each with a test

These hold for every option; one that cannot meet them is out whatever it saves.

- **Owner:** the owner is part of every key, also for question vectors, because a fast answer would show that somebody else asked the same thing.
- **Book changed or deleted:** the key holds the book set and the latest successful ingestion job of each book, read from Postgres on every request. The app already makes that read, so a deleted or re-indexed book misses by itself and nothing has to be cleared in time.
- **Settings:** the key holds every setting that changes the result (embedding model, reranker, depth, number of passages, cut-off, and for answers the answer model and the prompt).
- **Earlier turns:** a whole answer is cached only for a question without history. Search results use the string really searched for, which includes the previous question.
- **What is never stored:** an answer that failed or was cut off.
- **Store down or slow:** reads and writes give up after 50 ms, and the question is answered without the cache.
- **Lifetime:** 24 hours at most. A deleted book's text would otherwise stay in the store unseen; the ADR says whether deletion must also clear it at once.

## Changed before the first run

2026-12-24, with no time and no similarity measured yet:

- **5% instead of 10%.** A cache that answers a share *r* of the requests cannot cut the mean by more than *r*. With "10% saved at a repeat rate of 10% or less" every option fails before it is measured. At 5%, a repeat must save at least half of its time for the cache to be built at a 10% repeat rate.
- **Which setup decides.** The reranker is off by default, so the runs without it decide. The runs with it are reported, and the ADR says if they would change the choice.
- **Refused questions.** The app answers a question under the abstain cut-off with a fixed text and does not call the model. Its first token is counted as the app sends it, right after the search. The model is timed for these questions too, but that time is reported apart.
- **Steps every option keeps.** The read of the books and their latest jobs is timed and counted in every arm, also in the one without a cache.
- **Traffic.** New questions in the 1,000 computed requests draw their times from the 208 measured ones, with replacement. The replay of run 4 is compared with the times of run 1 for the same questions in the same order.
- **Disturbance.** The timing runs go in batches. Before each question a fixed piece of processor work is timed; a batch whose median is over 1.3 times that of the calm start is run again, at most three times, and the rejected batch stays in the results, marked.
- **Similar wording: both halves are tested.** With 0 errors among the 52 or so hard questions of one half, the upper end of the interval is already 6.9%, so "at most 5%" could not be met by any result. Now each half gets the cut-off chosen on the other half, and the errors of both are added up (105 hard, 208 ordinary, 208 same-meaning pairs). Every question is still judged at a cut-off chosen without it. 0 errors in 105 gives an upper end of 3.5% and passes; 1 gives 5.2% and fails. The cut-off to ship would be the higher of the two.
- **Similar wording: what a hard question is compared with.** The question it was made from.
- **No runs with the reranker.** The reranker's server stops at start on this PC: it needs a newer card than the GTX 1060 ("Runtime compute cap 61 is not compatible with compile time compute cap 75"). On the processor it takes about 58 s a question. So run 1 has only the setup that decides, without the reranker, and run 4 checks the computation in that same setup. What the reranker would change is only estimated, from the laptop's published times, and marked so. Considered: another reranker program that supports the card, which would time something the app does not use; and moving everything to the laptop, which would delay a result this part cannot change.
- **The model server has a cache of its own.** Seen in the trial (6 to 8 questions, no result): the server inside Ollama keeps finished prompts in memory, about 30 MB each, up to 8 GB. A repeated question whose prompt it still holds got its first token after about 0.05 s instead of 0.7 s, without any cache in the app. So there are two cases: the server has *forgotten* the prompt (many other questions since, a restart, another copy) or still *remembers* it. The *forgotten* case comes from runs 1, 2 and 4, made with that memory switched off, so run 4 checks the computation cleanly. For the *remembered* case a new run 4b sends the same 200 requests with no cache in the app and 2 GB of that memory (8 GB does not fit beside the rest on this PC), and takes the mean first-token time of the repeats whose prompt was read in under 0.1 s. A cache is built now only if it pays at 10% or less in **both** cases; otherwise the ADR names both rates.
- **Order.** Run 5 goes first: it times nothing, and if similar wording fails its limit, the nearest-question lookup needs no store timing.

## Changed after a check against published practice

2026-12-24, still with no time measured (run 5 was done and its result known). The plan was compared with published guidance and with the code of five open-source question-answering apps; the notes are in the comment on #513. The runs and the pass rules stay as they are.

- **What the 10% repeat rate rests on.** Published figures: 5 to 15% of repeated questions for conversation-like and specialised use (one paper, no trace published), and 31% of a user's questions *similar*, not identical, to one of their own earlier ones (20 people, 27,000 queries). None is an app for questions about documents, so our own repeats still have to be counted. The 5% and 100 ms limits have no published counterpart and stay our own guess.
- **Model time saved per request is reported too.** A whole-answer hit also frees one of the few answer places, which is what limits this app under load. It is computed from run 1 and does not change the pass rule.
- **Similar wording: a narrower conclusion.** Run 5 shows that a similarity cut-off *alone* is unsafe. It does not show that similar wording can never work: the usual repair is a loose cut-off plus a yes-or-no check by a model. Whether our 0.5B model can do that check is not tested, and as run 5 has been seen, such a run would be exploratory.
- **Safeguards added for the build issue:** several identical questions at once cause one computation; hits, misses and errors are counted; the store has a size limit; the stored format has a version; the load is tested with the cache off.
- **Confirmed by practice, and cited on the page:** the document version and the owner in the key, no answer cache when there are earlier turns, cut-off answers never stored, a store error counted as a miss, exact wording before similar wording. Of the five apps two cache question vectors, one caches whole answers, and none was found to cache search results.

## Hardware

The PC (GTX 1060 6 GB, capped at 90 W), models in containers. The script writes processor, card, cap and memory into the raw results. Times from the laptop pages are not mixed in.

## What each outcome means

- One option pays at 10% or less and passes the safety tests: the ADR picks it, with the store that meets the read target at the least cost, and a new issue builds it. If that store is Redis, the build waits for #502.
- None does: the ADR says nothing is cached yet and names the rate that changes this, and a new issue counts the real repeat rate.
- Similar wording fails its error limit: it is not offered, however much it saves.

## Judged before the similarities were read

2026-12-24: the 208 nearest `seen` questions were read next to their `blind` question, from the texts only (by Claude Opus 5.6). None asks the same thing, so no pair is left out.
