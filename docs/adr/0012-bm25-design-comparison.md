# 0012: The keyword leg ranks with pg_textsearch, in one shared index over all books

**Status:** Superseded by [0023](0023-keyword-search-in-qdrant-by-default.md), built in [#461](https://github.com/phuchaitt3/book-rag-app/issues/461)   **Date:** 2026-12-23
**Decided by:** owner (the choice, designs and criteria), agents (details)   **Confidence:** medium
**Review:** [#423](https://github.com/phuchaitt3/book-rag-app/issues/423)

## Context

[ADR 0011](0011-bm25-in-postgres-stored-statistics.md) computes BM25 in Postgres from stored per-book statistics. At 20,000 chunks and 86 books on a Kaggle CPU, the keyword leg took 64 ms for one book and 876 to 1,058 ms for ten books, far above the vector leg (18 to 34 ms); at 5 requests per second the ten-book cases queued (smoke runs, measured 2026-12, #418). Scalability comes before features in this project, and the 1M-chunk run in #418 should measure the design that will be kept.

The saved query plan for one 20,000-chunk search shows why. The query unpacks the word list of each candidate chunk once per query word: 456 unpackings for 38 candidates and 12 query words, about 44 of 59 ms (measured, diag-20000-as_is.txt). The index scan also returned 6,207 chunks from all books to keep 38 (3.4 ms). So the order of the joins is part of the cost; turning off the nested-loop plan was 18 times slower, so planner switches are not a fix.

## Options considered

1. **Today's query (baseline).** Same tables. Known cost above.
2. **Fixed query.** Same tables; each candidate chunk is unpacked once. Smallest change; scores identical by construction. It may still grow with the library because the index scan reads chunks of other books.
3. **Word list.** One row per (book, word) holding packed arrays of chunk reference, word count and what is needed for chunk length, plus the word's document frequency. One statement serves all books in a search. Per-book statistics stay. A row per word per chunk was rejected: about 250M rows and tens of GB at 1M chunks (estimate).
4. **pg_textsearch (Timescale), shared index with a book filter.** PostgreSQL licence, installs as an extension. It ranks with statistics over the whole index, not per book, and applies other conditions after ranking. Scores therefore cannot equal today's; quality is checked instead (criterion 5). No source documents why the scope is the whole index.
- **Not tested:** one pg_textsearch index per book. Practice does not scale to thousands of indexes: Postgres planning time grows linearly with the number of partitions, and Elasticsearch advises a shared index once tenants are many (search snippets, checked 2026-12-20; see the links in the comment on #423). ParadeDB (AGPL; free edition has no physical standby copies of its indexes; grouping by book is beta). VectorChord-BM25 (AGPLv3 or ELv2; tested only on English; returns the top 100 by default, so a book filter can lose results).

## Decision

Adopt design 4: the keyword leg ranks with `pg_textsearch` over one index shared by all books, one book filtered inside the index and several books filtered after ranking. The app uses it since [#461](https://github.com/phuchaitt3/book-rag-app/issues/461) (`lexical.py`, migration 0009); this record supersedes [ADR 0011](0011-bm25-in-postgres-stored-statistics.md).

**Accepted with one criterion failed** (owner, 2026-12-23). Full run on a Kaggle CPU (4 cores, fsync off, data in memory; not laptop or production times; [result](https://github.com/phuchaitt3/book-rag-app/issues/423#issuecomment-7938483275)), at 199,875 chunks:

| Criterion | Today's query | Design 4 | Verdict |
|---|---|---|---|
| 1. Median, one / ten normal books | 207 / 1,950 ms | 10 / 41 ms | passes |
| 2. Growth 20k to 200k: one / ten normal / ten mid-size books (limit 1.5) | 1.56 / 2.2 / 5.64 | 1.09 / 4.56 / 2.56 | **fails** on ten books |
| 3. p95 at 5 searches/s: one / ten normal / ten mid-size books | 35 / 59 / 46 s, errors | 44 / 82 / 55 ms, no errors | passes |
| 5. Hit@5 (measured locally, below) | 89.9 PDF, 89.9 HTML | 89.9, 90.4 | passes |
| 6. and 7. Disk, time to add a book (against today) | 1.0 | 0.33, 0.9 | pass |

Criterion 4 applies to designs 2 and 3 only.

Reasons:
- It was the only design that kept up with 5 searches per second at 200,000 chunks. The fixed query and the word list failed that and the median limits, and both changed two top-30 lists there.
- It passes the quality bar, needs the least disk and replaces our own scoring code.
- The failed growth limit and the 50 ms limit had no recorded basis, so the owner set them aside as deciding (2026-12-22). The ten-book median and p95 are inside their limits at 200,000 chunks; above that size nothing is measured.
- The ten one-book searches that passed the growth limit locally are not used: they were 6 to 7 times slower at 20,000 chunks.

## The comparison

Designs 1 to 4 were compared on keyword search alone, at about 20,000 and 200,000 chunks, with the same data and queries.

Pass criteria (set 2026-12-20, before any run):
1. Median at 200k with nothing else running: one book at most 20 ms; ten books at most 50 ms; and at least 3 times faster than today's query at the same size.
2. The median grows at most 1.5 times from 20k to 200k at equal book sizes.
3. At 5 searches per second, a mix of the four search kinds: p95 at most 150 ms for one book, ten normal books and ten mid-size books, each judged on its own; no errors. The big book's p95 is reported without a limit.
4. Fixed query and word list: the same top 30 as today for every query; only equal scores may swap.
5. pg_textsearch: fused Hit@5 at most 1 point below today's (90.4 PDF, 89.9 HTML, 208 questions); top-30 overlap reported.
6. Keyword-search disk at most 2 times today's (130 MB at 20k).
7. Time to add one 250-chunk book at most 2 times today's.

Build time and time on the largest book are reported without a limit. Sizes at 1M are labelled as estimates.

Book sizes (set before any real run): a normal book has 375 chunks, the ten mid-size books 750 and the one big book 3,750, so about 20,000 chunks is 34 books and about 200,000 is 514. 375 is an estimate of a normal book, not a measurement: of 10 scanned Vietnamese books from Wikimedia Commons, only 2 had any text layer (70 and 72 chunks, from partial and error-filled text). The big and mid-size books are smaller multiples of a normal one than in #418, so that the smaller size keeps at least ten normal books.

Winner: the fixed query if it passes everything. Otherwise the word list if it passes. pg_textsearch replaces either only if it passes everything and is at least 2 times faster in the ten-book cases at 200k. If none passes, the result goes to the owner.

## Why these designs and criteria

The simplest change goes first because it keeps scores identical and the tables as they are. The word list is the fallback because it removes the cross-book scan, at the cost of a new table. pg_textsearch is included because it could remove our own scoring code, but it changes the statistics, so it must also earn a quality bar.

Assumptions that would change the answer: the 20,000-chunk figures are smoke runs on a free CPU, not final; the cost growing with the library is a hypothesis (inference from one plan); pg_textsearch may not install on Kaggle, and it may have no suitable host in production (checked 2026-12-23, see "Where design 4 can run").

**How design 4 selects books (set before any real run).** A local check at 199,875 chunks (laptop, CPU turbo off, 1 GB of shared buffers, 40 searches per case unless noted; not a result of the comparison) found that the first version missed criterion 1 for one 375-chunk book: the planner scored all 375 chunks one by one (209 ms, 6 searches), and forcing the ranking index did not help (128 ms, 40 searches), because it read past about 9,700 chunks of other books. Design 4 now has two statements:

| Median, ms | 20k, marker | 20k, filter after ranking | 200k, marker | 200k, filter after ranking |
|---|---|---|---|---|
| One normal book | **8** | 12 | **6** | 128 |
| Ten normal books | 15 | **7** | 77 | **36** |
| Ten mid-size books | 12 | **7** | 35 | **20** |

- One book: each chunk's indexed text starts with a marker word for its book, and the search filters on that word inside the index. The index size did not change (295 to 296 MB).
- Several books: the book filter is applied after ranking, always through the ranking index.
- Chunks that match no query word are dropped, as designs 1 to 3 do.
- Considered and rejected: the marker for any number of books (one statement, but about twice as slow for ten); a book filter alone (128 ms for one book).
- Limits found: the filter inside the index takes at most 64 words; a longer one read the whole table (113 s), so it is capped, longest words first. Connections must set `default_text_search_config` to `simple`. The index column's planner statistics are turned off (they cost 11 ms of planning per search).
- Warning for the real run: with ten normal books the median grew about 5 times from 20k to 200k in both forms, so design 4 is likely to miss criterion 2 (at most 1.5 times). The criteria are unchanged.

## Quality result for design 4 (criterion 5, 2026-12-22)

208 blind questions, Hit@5 after fusion with the same vector leg, with 24 other real Vietnamese books in the index (about 7,400 chunks; [quality.py](../../experiments/bm25-options/quality.py), [quality_corpus.py](../../experiments/bm25-options/quality_corpus.py)). Measured on the laptop; correctness only, not speed.

| Books searched | Version | Today | Design 4 | Difference [95% interval] | Questions gained / lost |
|---|---|---|---|---|---|
| The right one | PDF | 89.9 | 89.9 | 0.0 [-2.4, 2.4] | 3 / 3 |
| The right one | HTML | 89.9 | 90.4 | +0.5 [-1.4, 2.4] | 3 / 2 |
| The right one and nine others | PDF | 82.7 | 86.1 | +3.4 [-1.0, 7.7] | 15 / 8 |
| The right one and nine others | HTML | 86.5 | 86.5 | 0.0 [-4.3, 3.8] | 9 / 9 |

- **Criterion 5 passes**, also against the published 90.4 on the PDF. The rule is on the measured difference; the intervals are too wide to exclude a loss of more than 1 point.
- Ten books: top-30 overlap with today's is 0.34, yet no worse. The keyword leg alone finds the passage in 82.2% (PDF) and 84.6% (HTML) against today's 61.1% and 65.4%, because today's search interleaves the ten books' lists by rank, so the right book's second-best chunk comes after every other book's best.
- The baseline is 89.9 on the PDF, not 90.4: the published figure predates #430 (k1 and b were cut to 1 and 0), and the re-measurement in #437 also gives 89.9. With the old k1 and b the keyword leg alone reproduces its published 86.5; the fused figure still differs by one question, cause not found.
- Limits: one question book, a library of 25 books rather than hundreds, and design 4's statistics change with the library.

## Ten books as ten one-book searches (design 4, local check, 2026-12-22)

One fix attempt for the ten-book growth: one statement runs a one-book search per book, each filtered inside the index, and merges the lists by score (`pgts_union` in [designs.py](../../experiments/bm25-options/designs.py), measured with [ten_book_check.py](../../experiments/bm25-options/ten_book_check.py)). Written out per book, not joined to a list of books, because the filter works inside the index only when its words are known at planning time.

Median, ms, 100 searches per case, both sizes and both forms in turn; two runs. Laptop: CPU at most 3.0 GHz, Lenovo Quiet, GPU capped at 1500 MHz, 1 GB of shared buffers. Compare the two forms with each other, not with the limits of criterion 1.

| | 20k, current | 20k, new | 200k, current | 200k, new | Growth, current | Growth, new |
|---|---|---|---|---|---|---|
| Ten normal books | 6.7 / 6.4 | 43.7 / 42.9 | 33.5 / 31.7 | 28.1 / 28.5 | 5.03 / 4.98 | **0.64 / 0.66** |
| Ten mid-size books | 7.8 / 6.4 | 55.8 / 46.1 | 23.3 / 18.0 | 37.3 / 31.2 | 2.98 / 2.80 | **0.67 / 0.68** |

- **The ranking is the same**: none of 440 ten-book queries (40 of them warm-up, not timed) had a different top 30; only equal scores swapped. The quality result above therefore carries over.
- **Growth meets criterion 2 locally.** The new form is slower at 20k than at 200k (cause not found; one-book searches show it too), which flatters the ratio. The pages read per search do not have that problem: about 28,600 at 20k and 28,700 at 200k (one plan each, ten normal books), against 3,800 and 14,400 for the current form.
- **The price is a high fixed cost**: 6 to 7 times slower than the current form at 20k. At 200k it is slightly faster for normal books and about 1.6 to 1.7 times slower for mid-size books. The gain is expected above 200k, which is not measured.
- **Criterion 1 (ten books at most 50 ms) is open.** Scaled to Kaggle, the estimate for 200k is about 35 to 70 ms (inference: Kaggle took about 1.3 times the laptop's time for the current ten-book search and about 1.9 times for one book).
- The current form stays the default of design 4 until a Kaggle run is approved and read.

## Where design 4 can run (vendor pages, checked 2026-12-23)

Correction: the first version of this record said that no managed Postgres host offering pg_textsearch was found. Four do. None was confirmed on version 1.6, which design 4's one-book search needs: 1.6.0 (2026-11-23) is the first release that applies the word filter inside the ranked index scan. Everything above was measured on 1.6.1.

| Route | Monthly price | Extension version | Main limit |
|---|---|---|---|
| Own server, 4 GB | EUR 5.99 before VAT (Hetzner, Germany or Finland; shown as unavailable when read) or $24 (DigitalOcean, Singapore), plus 20 to 30% for backups | 1.6.1, our choice | Updates, backups and security are ours |
| Tiger Cloud (the maker) | from $30; two free 750 MiB services (beta, US East) | 1.5.1 is the newest found | Extension on the free services not confirmed |
| Crunchy Bridge | $35 for 2 GB, plus $0.10 per GB | not stated | Hobby sizes are "not intended for production usage" |
| Google Cloud SQL | about $26 (1.7 GB shared) or $49 (1 vCPU, 3.75 GB), plus storage | not stated; added before 1.6 existed | Preview |
| AlloyDB | not checked | 1.3 | Too old for design 4 |
| Neon with its own `lakebase_text` | $0 up to 1 GB, then by use | another extension | Not measured; no way found to run it locally or in CI |

- **Size** (estimate): 200,000 chunks need about 3 GB, mostly vectors and their index, so 4 GB of memory; about 10,000 chunks need about 0.2 GB.
- **Not listed by:** AWS RDS and Aurora, Azure, Aiven, DigitalOcean's managed service, Render, Neon, Supabase.
- **For now the app runs on the owner's laptop (owner's decision, restated 2026-12-23, to avoid renting a server).** Design 4 already runs there with the image the tests use, so hosting does not block accepting it and nothing is rented.
- **If the app goes online later:** compare the routes above again, because versions and prices change. The plan in #23 is Neon, which does not offer pg_textsearch, and no free route for design 4 is confirmed.

## Consequences

- Good: the 1M run in #418 measures one chosen design; one statement serves a search over many books.
- Bad: a chunk's score depends on every book in the index, including other users' books, so one user's upload can change another's ranking.
- Bad: ten-book search time grows with the whole library (criterion 2); the first thing to look at when the library passes 200,000 chunks.
- Bad: the database needs an image with `pg_textsearch` 1.6 or later, preloaded, and no free managed host is confirmed ("Where design 4 can run"). This matters at deployment, not for the laptop.
- Neutral: the app change (#461: image, migration, index for existing books, removal of the old search, tests moved from `experiments/bm25-options` to `apps/api/tests`) lands before #418's full run.
- Known gap: whether a pg_textsearch partial index keeps its own statistics is not documented; it is out of scope here.

## Change log

- 2026-12-20: proposed (#423).
- 2026-12-22, before any real run: book sizes recorded; criterion 3 is judged per search kind and the big book has no limit there, because one p95 over the mix lets the slowest kind decide and hides the others (suggested by an agent; #423).
- 2026-12-22, before any real run: design 4 selects one book inside the index and several books after ranking, and drops chunks that match no query word (decided by an agent from a local check; #423). Criteria unchanged.
- 2026-12-22: criterion 5 measured for design 4 with other books in the index: passes. Criterion 2 still fails (#423). Criteria unchanged.
- 2026-12-22: ten one-book searches in one statement checked locally as the one fix attempt for design 4's ten-book growth; criteria unchanged (#423).
- 2026-12-23: hosting checked; the statement that no managed host offers pg_textsearch is corrected (#423). Status unchanged: the owner decides.
- 2026-12-23: the proposal to rent a server is withdrawn; the app runs locally for now (owner, #423). Status unchanged.
- 2026-12-23: the owner accepts design 4; status Accepted, title and Decision now state the choice, full-run results added (#423, #461). Criteria unchanged.
- 2026-12-23, built (#461): the owner check is an array of the owned books, not a join, because the join made the planner score a small user's chunks outside the index; speed for small and mid-size users at 20,000 chunks in [e2e-real-model.md](../benchmarks/e2e-real-model.md#re-measurement-with-the-pg_textsearch-keyword-search-461). The decision is unchanged.
- 2026-12-28: superseded by ADR 0023 for where keywords are searched; this design stays as the fallback (#618).
