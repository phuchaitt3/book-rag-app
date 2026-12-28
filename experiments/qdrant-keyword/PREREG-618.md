# Pre-registration: may keyword search move from Postgres to Qdrant? (#618)

Written 2026-12-28, before the search is built and before any run of this test. Trial runs only look for bugs, give the run time and settle the one choice named under "Trials". A limit, case or rule changed after a full run has been seen makes the affected result exploratory, and the result page says so.

Plan: Opus 5.6, 2026-12-28, not checked by anyone else.

## Brief: what a builder needs without reading the older records

- **Question:** may [ADR 0022](../../docs/adr/0022-keyword-search-in-qdrant.md) be accepted?
- **Today's search:** `apps/api/src/book_rag_api/lexical.py`. Search words are the words of a text plus each pair of neighbours; `bm25_doc` and `bm25_words` (migration 0009) write them as text separated by spaces. `bm25_doc` starts with a marker word for the book, which Qdrant must not get.
- **Qdrant in the app:** `vector_index.py`: one collection, one point per chunk, holding the vector and `book_id`. Postgres loads the texts afterwards and drops what the user does not own.
- **To beat, at 1 million chunks** (Kaggle, two runs, [qdrant-ships.md](../../docs/benchmarks/qdrant-ships.md)):

| Case | Keyword median ms | Vector median ms | Searches a second that held |
|---|---|---|---|
| A, one book of 1,000 chunks | 14.6, 16.7 | 14.5, 17.2 | at least 113, 80 |
| B, ten books of 1,000 | 93.5, 96.1 | 17.1, 17.8 | 10, 10 |
| C, ten books of 2,500 | 92.1, 92.1 | 19.9, 20.1 | 10, 10 |

- **Code to reuse:** `experiments/qdrant-ships/ships.py` (fill, judged searches, damage, crash), `judge.py` and `ships_lib.py` (the rule as code), `experiments/qdrant-compare/driver.py` and `compare_lib.py` (senders, rate steps), `experiments/bm25-options/quality.py` (answers found in one book and in ten).

## What the checks found

Laptop, throwaway containers, 2026-12-28. The scripts and raw results are in this folder. They answer whether the design is possible; they are not results of this test.

| Check | Answer | Evidence |
|---|---|---|
| 1. BM25 in 1.20.0? | Yes, it is the first version with it. **Use 1.21.0** | [release notes](https://github.com/qdrant/qdrant/releases/tag/v1.20.0); it ran |
| 2. The app's words unchanged? | Yes, with the `whitespace` tokenizer and `lowercase` off | 1,617 words, pairs and odd strings each found in exactly the right chunks; same ranking as a plain BM25 in 205 of 205 queries ([terms.json](results/terms.json)) |
| 3. Book filter inside the ranked search? | Yes. In 1.20.0 every match in the library is still visited; 1.21.0 goes straight to the chosen chunks when they are few | [change 11615](https://github.com/qdrant/qdrant/pull/11615) and the times below |
| 4. Whole library or per book? | Both work, 205 of 205 queries each. The test keeps the whole library, as today | [terms.json](results/terms.json) |

Median server time in ms, 100 searches, 4 segments, chunks of 120 made-up words without pairs ([filter.json](results/filter.json)):

| Chosen books | 1.20.0, 50,000 chunks | 1.20.0, 200,000 chunks | 1.21.0, 50,000 chunks | 1.21.0, 200,000 chunks |
|---|---|---|---|---|
| One book of 1,000 | 2.6 | 4.4 | 1.0 | 0.9 |
| Ten of 1,000 | 2.0 | 3.9 | 2.5 | 1.7 |
| Ten of 2,500 | 2.1 | 3.7 | 1.6 | 3.2 |
| Ten of 5,000 | not run | 4.2 | not run | 4.3 |
| No filter | 1.6 | 3.2 | 1.8 | 2.6 |

In 1.21.0 one book costs the same in both libraries; ten books of 2,500 cost twice as much in the larger one. All are a few milliseconds. Other programs were running, so differences under about 1 ms mean nothing.

- **The shortcut has an end:** at most 4,999 chosen chunks per segment (1,500 in a segment still being written). Ten books of 2,500 in 4 segments are about 6,250 each, so they get no shortcut.
- **The ranking differs from today's.** Of the first 30 passages 85% are the same. Today's index parses the prepared words a second time and so counts the parts of a hyphenated name twice; a plain BM25 on such doubled words shares 99% with it. The book used, a history of Vietnam, is full of such names.
- **Memory while building is the risk.** 40,000 chunks with word pairs as varied as in that book, index on disk, one segment built at a time ([memory.json](results/memory.json)):

| | Full-text index | Sparse vectors |
|---|---|---|
| Highest own memory while filling | 1,945 MB | 792 MB |
| After a restart | 27 MB | 93 MB |
| Disk | 476 MB | 387 MB |

With default settings the full-text container was stopped at a 1.7 GB limit before 40,000 chunks (seen, not saved as a file). An earlier trial, with pairs that were nearly all different, was stopped at 3 GB with 200,000 short chunks.

## Setup

- **As in [PREREG-561.md](../qdrant-ships/PREREG-561.md):** data, books, held-back queries, 30 results per search, cases A, B and C, rate steps, 1,500 judged searches at 5 a second, processors, machine type, the check running once inside each judged measurement.
- **Different:** Qdrant 1.21.0. Each case is measured with keyword search in Postgres and in Qdrant, in the same run and in turns, with vector search in Qdrant for both. Postgres keeps its keyword index during the test.
- **Four runs:** 200,000 and 1,000,000 chunks, each with query seeds 618 (a) and 619 (b). 500,000 is left out: the decision rests on 1 million, and 200,000 shows the growth.
- **Index settings:** `whitespace`, `lowercase` off, `k` 1.2, `b` 0.75, everything else as Qdrant sets it, except what the trial settles.
- **Quality** runs on the same code, apart from the speed runs: the 208 questions, PDF version, through the app, with and without the reranker, both keyword searches in one session.

## Limits

At 1 million chunks, in cases A, B and C, for keyword search in Qdrant:

1. **Speed:** the median of the keyword part is at most the median of the vector part of the same searches. *Reason: both parts of a question run side by side, so a keyword part that is not slower no longer sets the pace. Today B and C miss this about five times over.*
2. **Whole search:** p95 at most 300 ms at 5 searches a second, no errors, mean recall@30 of the vector part at least 0.95. *Reason: the app's targets since #491; they also guard the change to 1.21.0.*
3. **Rate:** B and C hold at least 20 searches a second. *Reason: today both hold 10, and two runs of the same code differ by up to one step (10, 14, 20), so two steps up are a real gain.*

At both sizes:

4. **Same chunks:** after the first fill, after the damage and after the crash of PREREG-561, both stores hold the same chunk ids, and every point in Qdrant has its words. *Reason: target 4 of PREREG-561; the words are new.*
5. **Memory:** the fill ends without Qdrant being stopped for lack of memory, on the test machine (about 32 GB, shared with Postgres). *Reason: an index that cannot be built there cannot ship. A smaller figure would be a guess, because no server is chosen yet.*

Quality:

6. **Answers found:** Hit@5 (the right passage is among the first five) at most 1 point below today's search, which is 2 of 208 questions, without the reranker and with it. *Reason: the limit that today's search had to meet in [ADR 0012](../../docs/adr/0012-bm25-design-comparison.md).* The interval is reported too. It will be about 2.4 points wide on each side, so a pass does not exclude a loss slightly over 1 point.

## Rule

- **Pass:** every limit is met in both runs. ADR 0022 is accepted and the default switches.
- **Fail:** the same limit is missed in the same case in both runs, or limit 6 is missed. Today's search stays.
- **The runs disagree:** a third run at that size with seed 620, after asking the owner. Two of three decide.
- A run that stopped early for a reason other than limit 5 is repeated and does not count.
- **If only limit 6 fails,** one second try is allowed: Qdrant gets the words split twice, as today's index counts them. It must meet the same limit, and the page reports both tries.
- **After a fail:** because of limit 5, sparse vectors (A2 in the ADR) are built and tested with these limits. Otherwise option B is next: ten one-book searches, merged. C stays last, because it cannot be undone easily.

## Trials, before any full run

1. **All steps at 20,000 chunks.**
2. **Quality first.** It needs no long run, and a fail there saves the rest.
3. **Fill only, 1 million chunks.** If Qdrant is stopped for lack of memory, the fill is repeated once with `max_optimization_threads` 1 and the index `memory` set to `cold`. The first setting that works is used in all full runs. If neither works, limit 5 has failed.
4. **Are the made-up word pairs realistic?** Report how many different pairs the test data has per chunk, next to the real book's 48,160 among 87,467. Fewer than the real book would flatter the memory of both searches, and the page then says so.

## Reported, not judged

- Growth of each median from 200,000 to 1 million, for both keyword searches.
- Qdrant's own memory: highest while filling, and after a restart. Disk of the keyword index in each store. Time of the first fill, and of adding one book.
- Number of segments, because it decides which searches get the shortcut.
- Hit@5 with nine other books chosen too, for both searches.
- Processor time per search in each store.

## Limits known in advance

- Passages as queries, sender and stores on one machine, both stores in memory: as in PREREG-561.
- One question book. How often names are hyphenated differs between books, and that is where the rankings differ.
- Made-up words cannot show the memory of a real library exactly.

## For the build

- Behind the existing search interface, chosen by a setting whose default is today's search. File the issue that removes the setting in the same pull request.
- Points written before the move have no words, and the regular check counts only chunks. Fill a new collection instead of adding words to the old one.
- `qdrant-client` 1.21.0 has the matching query type (`TextQuery`).
