# Pre-registration for the multi-chunk question set (issue #183)

Written and committed before any multi-chunk question was drawn, written or scored. A rule below is not changed after results; a change would be a new, dated section with the reason. Scoring code: [multichunk.py](multichunk.py). Questions: written by Claude (Sonnet 5.5) in the worker's own session, not the DeepSeek API (owner decision 2026-11-24, issue #183).

## 1. How the set is generated

- **Spans.** `multichunk.py spans` draws 30 spans with seed 183 from the 359 chunks of `data/chunks.jsonl` (made by `fetch_book.py`): sizes 2, 3 and 4 chunks in the proportion 12 : 12 : 6. All chunks of a span lie in one section (the span may not start in the appendix), each chunk has at least 300 characters, and any two chunks of a span are at least 2 positions apart (so their overlap regions differ and the chunks are distinct pieces of evidence).
- **Writing.** The writer reads the span's chunks and writes one question that **needs every chunk of the span**, an answer, and for each required chunk one **evidence sentence copied verbatim from that chunk** that carries the part of the answer only that chunk gives. A span for which no such question exists is skipped and logged, not replaced by a hand-picked one (the next unused span from the same seeded draw is used, to reach 30 or run out of the 60-span draw).
- **Gold.** One entry per required chunk: the source chunk plus every other chunk that holds the same evidence sentence (the overlap copies). `multichunk.py build` checks each evidence sentence occurs verbatim in its source chunk; a question failing this is dropped.
- **Standing alone.** The question names no chunk, page or "the passage". Same four review criteria as #178: the evidence answers the question; the question stands alone; the answer adds nothing from outside the book; every chunk of the span is needed (checked by the self-review below).
- **Separate set.** Written to `questions.multi.jsonl`, `kind: "multi"`. It never mixes with `questions.jsonl`, so the single-sentence figures stay comparable.

## 2. Metric

- **Recall@k** (k = 5 and 10; k = 5 is the headline): for a question with R required chunks, the share of the R that are **found** in the top k, where a required chunk is found if any of its copies is in the top k. Mean over questions.
- **Hit@k** (k = 1, 5, 10): at least one required chunk found (the single-sentence metric, for comparison).
- **All@5** (secondary): every required chunk found in the top 5.
- Intervals: 95% percentile bootstrap, 2,000 resamples over questions, seed 183. Differences between arms: paired resamples. Reported by span size too (2, 3, 4).
- Recall@k cannot exceed k / R; for R = 4 and k = 5 this is no limit. The note says so.

## 3. Arms

Arms are those of `docs/benchmarks/book-retrieval.md`: 3 (bge-m3, chunk index), 4 (bge-m3 + BM25, RRF k=60), 5 (arm 4 + bge-reranker-v2-m3 top 20), BM25 alone.

- **Run by this worker (no GPU, no model download):** BM25 alone, with the same tokeniser and parameters as `bench.py` (k1 = 1.2, b = 0.75). A uniformly random ranking is the floor. The claim made from this run is limited to BM25 and to how its Recall@5 compares with its Hit@5 on this set and on the single-sentence set (86.1%/91.8% Hit@5, blind/seen).
- **Not run here:** arms 3, 4, 5. They need the bge-m3 model and the reranker on a GPU. `multichunk.py` scores any ranking file (`{id: [chunk ids]}`), and `bench.py` is not changed, so a GPU run only has to write rankings. The issue's second done-when item (how the arms rank) stays open until that run.
- No hypothesis is tested on BM25 alone beyond reporting its numbers with intervals.

## 4. Checks

- **Closed-book filter: not done for this set.** The writer saw the chunks, so it cannot answer closed-book without leakage, and an independent answerer (a second model) is not available to this run. Every question carries `closed_book_correct: null`. A later run must fill it with a model that has not seen the span.
- **Leakage guard:** the same test as `bench.py`: no question's normalised text occurs inside any chunk; word overlap with the gold chunks reported.
- **Self-review (not independent, same model):** a second pass over every question against its evidence, listing each that fails a criterion in section 1; flagged questions are dropped or fixed and listed in `review-183.md`.
- **Human check (not done by the worker):** `review-183.md` lists a sample of about 10 minutes for the owner: every flagged item plus a control sample of 8 unflagged questions drawn with `random.Random(183)`. Until it is done the set is **LLM-reviewed only**.

## 5. Amendment, 2026-12-01: the rewritten set

**Why.** The owner stopped the human check of the first 30 questions and asked for a rewrite (issue #183, 2026-11-29): at least one question was ambiguous and its evidence did not name its subject, and others bundled unrelated facts. New questions must need their evidence **combined**, from spans that share a topic.

**What had been seen when this was written:** the first set's BM25 figures and the published single-sentence figures of every arm. No ranking of any new question existed, and no new question had been written. This section replaces sections 1 to 4 for the new set; the first set stays in git history (commit 0a7d33b) and its figures are not to be cited.

### 5.1 Spans that share a topic

`multichunk.py spans` (seed 1830) takes proper names from the book's chunks (runs of two or more capitalised words, or one capitalised hyphenated word; all-capital headings left out) that occur in 2 to 8 eligible chunks (at least 300 characters, not the appendix). It shuffles the names and, for each, draws 2, 3 or 4 of its chunks (proportion 6 : 3 : 1, fewer if the name has fewer), at least 2 positions apart and used by no earlier span. Spans may cross sections. Up to 150 candidate spans are drawn; the book gives 133 (120 of 2 chunks, 12 of 3, 1 of 4), because most names occur in only two eligible chunks.

### 5.2 Writing

The writer (Claude, Sonnet 5.5, in the worker's own session; owner decision 2026-11-24) reads the candidates in order and writes at most one question per span, until **40 questions** or the candidates run out. Every skipped span is logged with its reason. A question:

1. is one of three types: **compare** (two or more things set against each other), **cause** (a cause in one passage, its effect in another) or **summary** (how one subject developed across the passages). A list of unrelated facts is not allowed;
2. needs **every** listed chunk, and no single chunk of the book answers all of it;
3. stands alone: it names its subject unambiguously (full name or specific term) and mentions no chunk, page or passage;
4. for each required chunk quotes **verbatim** evidence that, read with the question, shows whom or what it is about;
5. adds nothing from outside the book;
6. is in the writer's own words as far as names, dates and terms allow.

A span may be narrowed to the chunks the question needs (at least 2), logged with the reason; no chunk outside the span is added as a required part.

**Gold.** One group per required part: the source chunk, every chunk holding the same evidence verbatim (overlap copies), and any other chunk that states the same part in other words, found by the writer's term search of the book (not by any retriever under test) and recorded with its own quoted evidence.

### 5.3 Checks

- **LLM review:** a second pass over every question against its evidence and the criteria above, by the same model that wrote it, so **not independent**. Failures are fixed or dropped before any ranking is run, and both are listed in `review-183.md`; doubts that remain are flagged there.
- **Leakage guard** (as `bench.py`): no question's normalised text is inside any chunk; word overlap with the gold chunks is reported, not used as a filter.
- **Closed-book filter: not done.** The writer has read the chunks, and no independent answerer is used. `closed_book_correct` is null.
- **Human check, not done by the worker:** every flagged question plus 8 unflagged ones drawn with `random.Random(1830)`. A question that fails is **dropped, never edited**, and the figures are recomputed from the committed rankings (no new model run). Until then the set is **LLM-reviewed only** and every figure carries that label.

### 5.4 Metric, arms, intervals

- **Headline: Recall@5**, the mean over questions of the share of required parts found in the top 5 (a part is found if any chunk of its group is there). Reported beside it: **Hit@5**. Secondary: All@5, Recall@10, Hit@1, Hit@10.
- **Arms**, with `bench.py`'s code and settings: 2 distiluse, 3 bge-m3, BM25 alone, 4 bge-m3 + BM25 by RRF (k = 60, 30 candidates per list), 5 arm 4 + bge-reranker-v2-m3 over the top 20. A random ranking is the floor.
- **Intervals:** 95% percentile bootstrap, 2,000 resamples over questions, seed 183; differences are paired over the same resamples. No correction for multiple comparisons.
- **Primary comparisons, on Recall@5 and Hit@5:** arm 4 − arm 3, arm 4 − BM25, arm 5 − arm 4. A difference is claimed only if its paired interval excludes zero.
- **How the arms rank against the single-sentence set:** the order of the arms by Recall@5 here, beside their order by Hit@5 on the single-sentence seen and blind sets. A swap is called a difference only if that pair's paired interval here excludes zero. Figures of the two sets are not tested against each other (different questions).
- **Run:** one private Kaggle kernel, one T4, fp32 (`FP16=0`, as the published run), which also reranks the single-sentence seen and blind sets as a control. Their figures are compared with the published ones and every difference over 1.0 point in Hit@1 or Hit@5 is reported.
- **Exploratory (no claim, no decision):** anything by question type or number of parts, Recall@1, per-question analysis, the word overlap, and any comparison not listed above. No fusion weight, depth or cut-off is varied.
- **No design decision follows from this run.** The app's retriever stays; the set widens what is tested. One book, one writer, at most 40 questions: intervals will be about ±10 points.

### 5.5 Added during the review pass, 2026-12-01, before any ranking of a new question

- **A fourth type, `bridge`:** one passage names the subject (for example which city) and another gives what is asked about it; neither alone answers. The writing pass had labelled these `summary`, which they are not. The owner's decision names comparison, cause and effect, and summary, so these are labelled apart, the human check is told, and the figures **without** them are also reported (exploratory). Primary figures use all questions.
- **A question is dropped when one passage alone answers it** even though another names the subject.
