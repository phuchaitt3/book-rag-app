# Do uploads slow down questions? (#515)

**Status:** done, 2026-12-25. Decision: [ADR 0017](../adr/0017-one-chunk-per-embedding-request.md).

**Result.** An upload now sends 1 chunk per embedding request instead of 32. At the embedding server alone, a question's p95 wait fell from 12.2 s to 0.6 s (69 and 56 questions) and the upload kept its speed (2.51 and 2.47 chunks per second). It does **not** make questions during an upload reliable when the answer model runs on the same graphics card: 21 of 159 still failed, against 25 of 117 before.

## Fixed before the runs (2026-12-24)

Plan: Opus 5.6, 2026-12-24, not checked by anyone else. It replaces the plan in #515, which was re-checked against the code first.

**Question.** How much later do answers start while a large book is being uploaded, what causes the delay, and what is the cheapest change that removes it? Does the app need to be split further for this?

### What the code says before any run

- The API and the upload worker send their texts to the same Ollama server. The worker sends up to 32 chunks in one request (`EMBED_BATCH_SIZE`), waits, stores them and sends the next 32.
- Ollama 0.40.17 loads an embedding model with one slot, whatever `OLLAMA_NUM_PARALLEL` says (`server/sched.go`, `load`: "Keep the existing serial load for llama.cpp non-completion models"). It embeds each text of a request as its own call (`server/routes.go`, `EmbedHandler`).
- So a question should wait for the texts sent before it, and a request of 32 texts should be no faster per text than 32 requests of one. If that holds, smaller upload requests cost uploads almost nothing. This is a prediction from reading the code; step 1 tests it.
- The worker of the answer-limit stack (`compose.answers.yaml`) already runs the product's own worker with the real model. Only the older load tests used the fake one.

### Outside practice

Elastic's documentation recommends separate deployments of the embedding model for search and for ingest, so that "the search speed remains unaffected by ingest workloads, and vice versa" ([Elastic, ELSER](https://www.elastic.co/docs/explore-analyze/machine-learning/nlp/ml-nlp-elser), read 2026-12-24). That is option C below. No source was found on the size of upload batches.

### Options, cheapest first

| | Option | Change |
|---|---|---|
| A | Today | uploads send 32 chunks at a time |
| B | Smaller upload requests | one setting |
| C | A second copy of the embedding model, for uploads only | one more container and its memory; the worker gets its own address |
| D | A queue that lets questions pass | new code in front of the embedding server |
| E | A separate search service | a network call per question, two things to release together |

An option is tried only if the one above it leaves a delay over a reference line or fails limit 3, and only if it addresses the measured cause. D and E get their own issue if C fails.

### Limits

**Changed 2026-12-25, before any run (user's decision):** the two numbers in limits 1 and 2 are chosen by judgement, not measured from this app's users, so they are **reference lines, not pass or fail**. The results show, for every size tried, how much later answers start and how much longer the upload takes, and the choice is argued from that trade-off. It also says whether the choice would change with a line at half or at twice the value; if it would, the page says that the numbers do not settle it. Limit 3 stays a hard one. The lines still pick which sizes step 2 tries and when to repeat, so that these are not chosen after seeing results.

1. **Questions.** While a book is uploading, p95 time to the first word is at most **1.0 s** longer than with no upload. Reason: 1 s is about the longest delay that does not interrupt a person's train of thought ([Nielsen](https://www.nngroup.com/articles/website-response-times/)); using it for an *added* delay is our own reading. With no upload, p95 was 1.7 s (#408).
2. **Uploads.** The upload takes at most **25%** longer than today's under the same questions. Own guess, nothing found: nobody waits in front of an upload, and there is no target for uploads in [slo.md](../operations/slo.md).
3. **Errors.** No question fails or is given up, and no upload job fails.

Starting point for the choice: the cheapest option that meets all three. If B is chosen, it takes the largest request size that meets them, because an embedding server that does work on many texts at once would gain from larger requests. If A already meets them, it stays.

### Step 1: the embedding server alone (a few minutes)

An upload is imitated by one request after another of 32, 8, 4, 2 and 1 chunks, about a minute each, while single questions are embedded at random moments. Read: how long a question waits, and chunks per second. Also with four uploads at once, for 32 and for the size chosen for B, because more upload workers multiply the wait.

It picks the sizes for step 2 and gives no final number: the largest size whose p95 wait is at most 0.7 s (leaving 0.3 s for the shared graphics card), and the next smaller one. If chunks per second fall by more than 25% at a size, that size is out.

### Step 2: the whole app

**Setup.** The stack of the answer-limit test (#408): two API containers behind a load balancer, one worker, real `qwen2.5:0.5b-instruct` and `bge-m3` in one Ollama on the graphics card, no reranker. The limit on answers in progress is off, so that a delayed question is measured and not refused; how often more than 4 answers were in progress is reported.

**Load.** Questions arrive at random moments, 0.2 a second (the light load of #408, 30% of what the answer model can do), whatever the answers do. In one round every arm gets the same moments but different questions.

**Changed 2026-12-25, before any run (user's decision, to save machine time):** one round of three arms instead of three rounds of four, and more only by the rule under "Judging". The cost: one run per arm has about 70 questions, so its p95 rests on the three or four slowest answers. A battery smoke run had been seen by then (a question waited about 12 s behind requests of 32 chunks, 0.4 s behind requests of one); no reportable result had.

**Arms.** Questions alone; the same with one large upload in today's setup; the same upload with the largest size that fits in step 1. The next smaller size is run only if that one is over a reference line or fails limit 3. The book is synthetic, new for every run, and long enough to last at least 70 questions in today's setup. Questions go on until the upload ends. The book is deleted after the run.

**Rounds.** One, with at least 70 questions per arm; two more when the rule under "Judging" asks for them, with the order of the arms changed every round. The trial run comes first and is not reported.

**Where the time goes.** For every question: time to embed it, time to search, time from the passages to the first word. The cause is the part that grows most between "alone" and "today".

**Judging.** Limit 1 is judged on the difference between the two p95 values, each over all questions of its arm; each round is also shown. Two more rounds are run for the arms concerned, and all three count, when the first round is too close to call: an added delay between 0.5 and 2.0 s, or an upload between 12.5% and 50% longer than today's (half and twice each reference line). Limit 2 then uses the median of the rounds. A result outside those ranges is reported from one round and says so.

**Disturbance.** A run in which p95 of the driver's own delay in sending is over 0.1 s is repeated, at most three times, and stays in the results, marked.

**Known in advance.** Synthetic books, one laptop in night mode (processor turbo off, graphics card at most 1350 MHz; #408 ran at up to 1500 MHz, so its times are not compared with these), one upload at a time in step 2. With a hosted answer model (ADR 0013) the graphics card would not be shared with answers, so only the embedding part of the result carries over.

## Results

### Step 1: the embedding server alone (2026-12-25)

| Chunks per request | Uploads at once | Questions | Wait p50 (s) | Wait p95 (s) | Longest (s) | Chunks per second |
|---|---|---|---|---|---|---|
| no upload | 0 | 54 | 0.12 | 0.17 | 0.22 | - |
| 32 | 1 | 69 | 7.75 | 12.22 | 12.56 | 2.51 |
| 8 | 1 | 74 | 1.72 | 3.19 | 3.66 | 2.46 |
| 4 | 1 | 72 | 1.15 | 1.64 | 1.92 | 2.45 |
| 2 | 1 | 68 | 0.46 | 0.92 | 1.07 | 2.46 |
| 1 | 1 | 56 | 0.27 | 0.60 | 0.64 | 2.47 |
| 32 | 4 | 57 | 42.02 | 47.92 | 49.26 | 2.62 |
| 1 | 4 | 65 | 1.73 | 2.03 | 2.33 | 2.47 |

One minute per row, `bge-m3` in Ollama 0.40.17 on the graphics card, laptop on mains in night mode (GTX 1660 Ti at 1350 MHz, processor turbo off). Questions arrived at random, one a second. Raw: [embed-wait.json](../../experiments/load/results/uploads/embed-wait.json).

By the rule above, only **1 chunk per request** goes to step 2: it is the only size with a p95 wait of at most 0.7 s, and no size lost more than 25% of the speed. There is no smaller size to try after it.

### Step 2: the whole app, round 1 (2026-12-25)

| Arm | Questions | Not answered | of these: search over 20 s | of these: no word for 30 s | First word p50 (s) | First word p95 (s) | Upload (s) |
|---|---|---|---|---|---|---|---|
| no upload | 70 | 0 (0%) | 0 | 0 | 1.7 | 3.6 | - |
| today, 32 per request | 117 | 25 (21%) | 22 | 3 | 21.1 | 28.7 | 575.4 |
| 1 per request | 159 | 21 (13%) | 0 | 21 | 9.0 | 27.0 | 716.7 |

One round, a 400-page synthetic book (800 chunks), `qwen2.5:0.5b-instruct` and `bge-m3` in one Ollama on the graphics card, laptop on mains in night mode (settings in [hardware-r1.txt](../../experiments/load/results/uploads/hardware-r1.txt)). First-word times count only the questions that got a word, so they are too low for the two upload arms. No run was disturbed. The limit on answers in progress was off; with the product's default of 4, some of these questions would be told "busy" instead.

Where the time goes (p50 / p95, seconds):

| Arm | Embed the question | Search | Passages to first word | Time with more than 4 answers in progress |
|---|---|---|---|---|
| no upload | 0.16 / 0.30 | 0.02 / 0.05 | 1.5 / 3.4 | 0% |
| today, 32 per request | 9.89 / 18.62 | 0.03 / 0.05 | 9.1 / 23.5 | 38% |
| 1 per request | 0.78 / 1.53 | 0.03 / 0.04 | 8.2 / 26.1 | 23% |

Questions whose passages arrived while no other answer was in progress, so that no queue is included (median, seconds; computed from the raw rows):

| Arm | Questions | Passages to first word | Passages to end of answer |
|---|---|---|---|
| no upload | 47 | 1.48 | 1.66 |
| today, 32 per request | 25 | 4.00 | 4.28 |
| 1 per request | 33 | 3.97 | 4.25 |

**Against the limits.** Today's setup and 1 chunk per request both fail limit 3 (questions fail) and are far over the reference line for questions. The upload at 1 chunk per request took 24.6% longer, inside the range in which the rule asks for two more rounds. The owner decided to skip them, so the 24.6% comes from one round and its spread is unknown.

**Cause (measured).** Smaller requests remove the wait for embedding. What remains is the answer model: while an upload runs, one answer takes about 2.6 times as long, even with no other answer in progress.

**Cause (inferred from these numbers).** The answer model and the upload share the graphics card. At about 4.3 s per answer the model can do about 0.23 answers a second, and 0.2 questions a second arrive, so answers queue. Options C (on the same card), D and E do not take the upload's work off the card, so they do not address this.

**Seen by hand, once, after the round:** embedding one text of 310 tokens took 0.54 s with nothing else running, with the card about 95% busy but drawing only 25 W. Whether the embedding server uses this card badly has not been checked.

## Conclusions (2026-12-25)

**Choice: B with 1 chunk per request.** It departs from the rule above: limit 3 is a hard one, and this option fails it on one card (21 of 159 questions, 13%, 95% interval 9 to 19%; today's setup 25 of 117, 21%, interval 15 to 30%). The two shares are too close to say that fewer questions fail (Fisher's exact test, p = 0.10). The owner chose it anyway, for these reasons:

- **The wait it removes is there on any machine** where uploads and questions share an embedding server that works text by text. Step 1 is the nearest measurement to the first deployment, whose answer model is a vendor's (ADR 0013).
- **It costs the embedding server nothing measurable:** all sizes from 1 to 32 gave 2.45 to 2.51 chunks per second.
- **The failures that remain have another cause**, the answer model on the shared card (inferred, see "Cause" above).

**Does the choice change with the reference lines at half or twice their value?** The rule's pick does, so the numbers alone do not settle it:

| Line | Half | As written | Twice |
|---|---|---|---|
| Questions (1.0 s), step 1: largest size that fits | none | 1 chunk | 4 chunks |
| Questions (1.0 s), whole app | both setups far over | both far over | both far over |
| Upload (25%), step 1 | all sizes fit | all fit | all fit |
| Upload (25%), whole app, one round | 1 chunk is over | 1 chunk fits, just | 1 chunk fits |

The first row keeps the 0.3 s that step 1 leaves for the shared card. The choice rests on the trade-off instead: 4 chunks per request would make questions wait longer (p95 1.64 s against 0.60 s) and upload no faster (2.45 against 2.47 chunks per second). Someone who ranks upload time first, with both models on one card, could reasonably keep 32.

**Not built: uploads that give way to answers.** The slow answers come from two models on one card. With each on its own machine, or with a vendor's answer model, that cause is gone, so this is recorded as a limit and has no issue. Options C, D and E were not tried: they do not take the upload's work off the card.

**Known limits**

- **One card for both models:** during an upload an answer takes about 2.6 times as long, and questions queue and fail.
- **Several uploads at once:** with four, the p95 wait was still 2.0 s at 1 chunk per request (65 questions). A second copy of the embedding model for uploads is the next step if that becomes normal.
- **Only Ollama with `bge-m3` on one laptop card was measured.** Another embedding server may do better with larger requests, and a hosted one adds a network trip per request (reasoned, not measured). Measure the size again on a switch.
- **Why the whole upload took longer is not known.** Step 1 shows no loss at the embedding server. More answers were finished during that upload (138 against 92) and every chunk is saved on its own; the two were not separated.
- **Less data than [#515](https://github.com/phuchaitt3/book-rag-app/issues/515) asked for:** one round and 70 to 159 questions per setup, not three rounds of 200 (owner's decision, to save machine time).
