# Embedding many books at once: which server? (#579)

**Status:** in progress, 2026-12-26. The plan is fixed and target 3 is checked for A2 and B1; the timing runs are not done.

**Question.** When several books are uploaded at once, should the app keep one Ollama server that embeds text by text, store the model in another number format, use a server that computes several texts together, or give uploads their own copy of the model?

## Fixed before the runs (2026-12-26)

Plan: Opus 5.6, 2026-12-26, not checked by anyone else. It replaces the proposal in #579.

**Seen before the targets were written:** today's figures from [uploads-and-questions.md](uploads-and-questions.md) (2.47 chunks per second and a p95 wait of 2.0 s with four uploads). Today's setup misses both targets below by those figures, so it is measured again as the reference and is not expected to win. No figure for any other option had been seen.

### Targets

All on the laptop, at the embedding server alone, with four uploads at once and one question a second.

1. **Questions:** p95 wait at most **0.7 s**. This is the line #515 used for the same step: 1.0 s of added delay ([Nielsen](https://www.nngroup.com/articles/website-response-times/), our own reading) less 0.3 s for the rest of the app.
2. **Uploads:** at least **4.4 chunks per second** in total. Four books of 1,000 chunks (a 400-page book, [ADR 0004](../adr/0004-ingestion-queue-in-postgres.md)) are then done in 15 minutes. After 15 minutes in the queue the app's own alert calls a book stuck ([alerts.yml](../operations/alerts.yml), `IngestionStuck`); today four such books take 27 minutes. That the alert's 15 minutes should cover four whole books is our own judgement. It replaces the 25% proposed in #579, which had no reason of its own for a new server.
3. **Same answers:** vectors of the option can be searched together with the stored ones, so no book has to be embedded again. On the 208 seen questions of the [book test set](../../experiments/book-testset/README.md), vector search alone, Hit@5 loses at most 2 questions net against today, both with new question vectors on stored chunk vectors and with new chunk vectors under today's question vectors. The 2 are our own guess at what is noise. An option that fails is not out, but its cost then includes embedding every book again.
4. **Errors:** no request fails.

### Options, cheapest first

| | Option | What changes |
|---|---|---|
| A | Today: one Ollama, model in 16-bit | nothing |
| A2 | One Ollama, model in 32-bit or 8-bit (Q8_0) | the model file |
| C | Two Ollama servers, one for uploads only, both with A2's format if that is faster | one more container and its memory |
| B1 | llama.cpp's own server, several texts per batch | another server program, already inside the Ollama image |
| B2 | Hugging Face TEI, several texts per batch | another image; needs a newer NVIDIA card than the GTX 10 series |
| D | Two copies of the better B | both |

**Why A2 is there.** On this card 16-bit was about 4 times slower than 32-bit for the reranker ([design 0009](../design/0009-reranker-local-tei-service.md)), and Ollama serves `bge-m3` in 16-bit. If the same holds here, a cheap change of file explains part of what a new server would seem to gain. A gain from the format belongs to this kind of card; a gain from batching does not.

**B1 needs its batch raised.** Its server puts texts of different requests into one batch (read in its source, `tools/server/server-context.cpp`, 2026-12-26), but the default batch of 512 tokens holds about one chunk. It runs here with 4,096 tokens and 8 slots. B2 gets 4,096 tokens too, or 2,048 if it runs out of graphics memory at the start, as the reranker did next to Ollama ([design 0009](../design/0009-reranker-local-tei-service.md)); the results say which.

### Runs

Script: [embed_servers.py](../../experiments/load/embed_servers.py). Every server runs in a container on the same card, one option at a time, started new for every round.

- **Same answers** (no timing, any machine): [embed_same.py](../../experiments/load/embed_same.py), for A2 in both formats, B1 and B2. A and C use a server and a file that this already covers.
- **Screening** (20 s a step, not reported as a result). It picks the fastest format for Ollama and for B1, one upload at a time, and the request size for B1 and B2 out of 1, 2, 4 and 8 chunks with four uploads: the size with the most chunks per second among those with a p95 wait of at most 0.7 s, or the size with the shortest wait if none has.
- **Round 1:** A, A2, C, B1, B2; 60 s with four uploads (judged) and 30 s with one (reported, to see whether the rate grows with the load).
- **Rounds 2 and 3:** the judged step again, in another order. An option that misses a target by more than a factor of two in round 1 is left out, and its row says "one round".
- **D** only if a B option meets target 2 and misses target 1.

**Judging.** Target 1 uses the p95 over all questions of an option's rounds, target 2 the median of its rounds. If the rounds of an option fall on both sides of a target, it gets two more rounds and all five count. A step in which p95 of the driver's own delay in sending is over 0.1 s is repeated, at most three times, and stays in the file, marked.

### Rule

1. The cheapest option that meets all targets ships.
2. If none does, the cheapest one that meets targets 1, 3 and 4 and is no more than 10% slower than A ships, and the ADR says that uploads miss their target. Questions go first, because a person waits for them.
3. If none meets target 1, today's setup stays and the ADR says why.

The page also says whether the choice changes with either number at half or twice its value.

**Known in advance.** One laptop card in night mode, synthetic text, the embedding server alone. A bigger card has more room to compute texts together, so batching may gain more there than here. The whole app is measured after the choice, before the default changes.

## Results

### Same answers (2026-12-26)

Vector search alone, 208 seen questions on 359 chunks. Today's server finds the right chunk in the top 5 for 182 of 208.

| Server and format | Cosine to today's vectors, median (lowest) | New questions on stored chunks | Today's questions on new chunks | Target 3 |
|---|---|---|---|---|
| Ollama, 32-bit | 1.0000 (1.0000) | 182 of 208 | 182 of 208 | met |
| Ollama, 8-bit | 0.9991 (0.9983) | 182 of 208 | 182 of 208 | met |
| llama.cpp's server, 16-bit | 1.0000 (1.0000) | 182 of 208 | 182 of 208 | met |
| llama.cpp's server, 32-bit | 1.0000 (1.0000) | 182 of 208 | 182 of 208 | met |
| llama.cpp's server, 8-bit | 0.9991 (0.9982) | 182 of 208 | 181 of 208 | met |
| TEI | not run yet | | | |
| Cloudflare Workers AI, hosted (2026-12-27) | 1.0000 (0.9997) | 182 of 208 | 182 of 208 | met |

So A2 and B1 need no book embedded again. Made on the PC (GTX 1060), without timing.

The Cloudflare row is not an option of this comparison; it is for the hosted copy ([ADR 0021](../adr/0021-hosted-embeddings-with-local-stand-in.md)). Its reference vectors were made again on the laptop (GTX 1660 Ti) with the same Ollama version and model. Raw: [same.json](../../experiments/load/results/embed-servers/same.json).

### Seen in a trial on the PC, not a result (2026-12-26)

To check the script, A, A2, C and B1 ran for 3 s a step on the PC's GTX 1060, an older card than the laptop's. Today's setup made about 9 chunks per second there with four uploads, against 2.47 on the laptop (one minute). Each step had 2 to 4 questions, so the waits say nothing. The setups differ in more than the card, so this proves no cause, but it fits the idea behind A2: the laptop's card is slow in 16-bit. If so, most of the shortfall belongs to that card and not to embedding text by text, and the ADR has to say so.
