# What a cache in the app would save

Measured 2026-12-24 ([#513](https://github.com/phuchaitt3/book-rag-app/issues/513)). Targets and rules were written before the runs, in [PREREG-513.md](../../experiments/cache/PREREG-513.md), which lists every later change and what was known at the time. The result feeds [ADR 0016](../adr/0016-no-cache-in-the-app-yet.md).

## Result

**No cache pays at the 10% repeat rate set as the limit, so nothing is cached yet.** The *repeat rate* is the share of requests in which the same owner asks the same question again over unchanged books. Nobody knows the real rate, so the table gives the rate from which each cache pays. *Pays* means that the mean time to the first answer token falls by at least 5% and by at least 100 ms.

| What is cached (in Redis) | Pays from, model server has forgotten the prompt | Pays from, it still remembers it | Saved at 10% repeats (forgotten) |
|---|---|---|---|
| Question vectors | never | never | 5 ms, 0.6% |
| Search results | never | never | 7 ms, 0.9% |
| Whole answers, same wording | 12.5% (12.4 to 12.6) | 65.0% (63.4 to 66.5) | 80 ms, 9.9% |
| Whole answers, similar wording | not offered: fails its error limit (below) | | |

208 questions, no reranker (the app's default). In brackets: 95% intervals over the questions. They do not cover differences between machines or days.

- **Why vectors and search results never pay:** the first token takes 812 ms on average, and 730 ms of that is the model reading the prompt. Embedding and searching take 77 ms together, so even if every question were a repeat, less than 100 ms could be saved.
- **Two cases, because the model server has a cache of its own.** It keeps finished prompts in memory. A repeat whose prompt it still held got its first token from the model in 78 ms instead of 730 ms, with no cache in the app (48 of 60 repeats, with 2 GB of that memory). The shipped setup allows 256 MB, about 8 prompts of this size, so *forgotten* is the usual case there.
- **The 100 ms limit decides, and it is our own judgement.** With the 5% limit alone, whole answers would pay from 5.1% (forgotten) or 22% (remembered).

## Time per request at different repeat rates

Computed for 1,000 requests from the measured steps and store times, in the *forgotten* case. The last column also counts the time the model spends writing, which matters because the app allows only a few answers at once.

| Repeats | Cache | Mean, ms | Median, ms | p95, ms | Model time saved per request, ms |
|---|---|---|---|---|---|
| 0% | none | 808 | 798 | 921 | 0 |
| | whole answers | 809 | 799 | 922 | 0 |
| 10% | none | 809 | 799 | 923 | 0 |
| | question vectors | 804 | 797 | 922 | 5 |
| | search results | 802 | 795 | 922 | 5 |
| | whole answers | 728 | 794 | 922 | 153 |
| 30% | none | 806 | 802 | 909 | 0 |
| | question vectors | 791 | 792 | 891 | 15 |
| | search results | 784 | 785 | 891 | 15 |
| | whole answers | 565 | 777 | 891 | 443 |
| 50% | none | 809 | 798 | 909 | 0 |
| | question vectors | 785 | 780 | 887 | 25 |
| | search results | 774 | 770 | 883 | 25 |
| | whole answers | 409 | 316 | 882 | 661 |

**Check of the computation:** 200 real requests with 30% repeats and search results cached in Redis averaged 768 ms; the computed figure for the same requests is 786 ms, 2.3% apart (allowed: 10%). Every repeat was found in the cache, and no new question was.

## Where a cache could live

1,000 reads, misses and writes per store and kind, with 10,000 items stored. The limit was 10 ms for the p95 of a read; all three stores meet it.

| Store | Read, mean / p95 | Miss | Write, mean / p95 | Memory or disk per whole answer |
|---|---|---|---|---|
| Process memory | 0.1 / 0.2 ms | under 0.1 ms | under 0.1 ms | 4.3 kB |
| Redis | 0.4 / 0.6 ms | 0.3 ms | 0.3 / 0.4 ms | 4.6 kB |
| Postgres | 2.3 / 2.9 ms | 2.0 ms | 2.2 / 2.8 ms | 1.3 kB (compressed) |

An answer is 4.0 kB on average, a search result 10.2 kB and a vector 4.1 kB. The choice of store moves the break-even rate by half a point at most.

## Similar wording: a cut-off alone is not safe

The similarity of two question vectors (bge-m3) was compared with a cut-off. *Changed detail* means that one name, reign, place or year differs, so the right answer differs too.

| Cut-off | Same meaning, recognised (of 208) | Different question, wrongly matched (of 208) | Changed detail, wrongly matched (of 105) |
|---|---|---|---|
| 0.80 | 198 | 2 | 53 |
| 0.90 | 139 | 0 | 27 |
| 0.95 | 71 | 0 | 8 |
| 0.99 | 3 | 0 | 1 |

The limit was at most 1% wrong matches seen, with the upper end of the 95% interval at most 5%, and at least half of the same-meaning questions recognised. No cut-off meets it. At 0.99, 1 of 105 changed questions still matches (upper end 5.2%), and only 3 of 208 same-meaning ones do.

This rules out a cut-off *alone*. The usual repair is a loose cut-off followed by a model that answers yes or no to "does this stored answer fit?" ([OpenRouter's test](https://openrouter.ai/blog/tutorials/semantic-caching/)). That test used a hosted model; whether the 0.5B model can do it was not tested.

## What would change the result

- **The reranker switched on (estimate).** It adds about 2.7 s to a search on the laptop ([e2e-real-model.md](e2e-real-model.md)). Added to these times, search results would pay from about 6%, and whole answers from 5 to 6%, in both cases. The two figures come from different machines, and the reranker does not run on this PC's card.
- **A slower first token.** At a mean of about 1 s instead of 0.81 s, whole answers would pay from 10% (forgotten case).
- **A measured repeat rate.** Published figures are 5 to 15% for conversation-like and specialised questions ([one paper](https://arxiv.org/abs/2510.26835), which publishes no trace), and 31% of a user's questions *similar* to one of their own earlier ones ([20 people, 27,000 queries](https://arxiv.org/abs/2403.02694)). Neither is an app for questions about documents. [#531](https://github.com/phuchaitt3/book-rag-app/issues/531) counts ours.

## How far to trust this

- **The rates belong to a local model on one PC.** With a vendor's model they have to be calculated again: the first token takes another time, and a stored answer also saves the price of the question.
- **One PC, one book, one question at a time.** Under load a hit also frees a place for another question; the page shows the model time saved, but no load test was run.
- **The runs without a reranker decide**, because that is the app's default.
- **The changed-detail questions were written by a model**, before any similarity was computed.
- **Disturbed batches were run again:** 2 of the 8 batches of the step timing. The rejected rows stay in the raw file, marked.
- **Answer quality was not looked at**, only time.

## Setup

- **Machine:** the PC, with an Intel processor (4 threads) and a GTX 1060 6 GB capped at 90 W. Docker had 7.7 GB of memory. All services ran in containers on one network, with both models fully on the card.
- **Models:** `qwen2.5:0.5b-instruct` for answers (the app's default) and bge-m3 for vectors, in the pinned Ollama image.
- **Data:** 359 passages of one book and the 208 `blind` questions of the [book test set](../../experiments/book-testset/README.md). Prompts have 2,740 tokens on average.
- **Raw rows:** [full.jsonl](../../experiments/cache/results/full.jsonl), with the hardware, card limit and commit of each run.

## Run it again

The passages are not in the repository; `CHUNKS_FILE` is the path of the test set's `chunks.jsonl`. The timing runs need a machine that does nothing else.

```
CHUNKS_FILE=<path> docker compose -f experiments/cache/compose.yaml up -d
python experiments/cache/run.py setup          # then similar, steps, stores, replay
CACHE_RAM=2048 CHUNKS_FILE=<path> docker compose -f experiments/cache/compose.yaml up -d
python experiments/cache/run.py replay-plain
python experiments/cache/report.py experiments/cache/results/full.jsonl
```
