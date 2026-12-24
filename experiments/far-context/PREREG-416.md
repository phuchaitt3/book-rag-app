# Chunks that depend on far text: rules fixed before the run (#416)

Plan: Claude Opus 5.6 (chat 3c4abf), 2026-12-24, not checked. Written before any result was seen.

## Question

A chunk can need text that chunk overlap (150 characters) does not reach. Do two small changes help the app find the right chunks: (1) adding the section title to the indexed text, (2) passing the chunks next to each hit as well?

## Setup

- **Book and questions:** *Việt Nam sử lược*, Quyển I, the 359 frozen chunks of the HTML version. 208 blind questions (`questions.jsonl`, kind `blind`): Hit@5. 40 multi-chunk questions (`questions.multi.jsonl`, #183): Recall@5, **exploratory**, because the owner has not checked them.
- **Pipeline:** the app's own code (`HybridRetriever`, `SqlChunkSearcher`, newest schema, pg_textsearch): 30 candidates per search, RRF k=60, reranker over the top 20. bge-m3 from Ollama, bge-reranker-v2-m3 from the app's TEI image. Each arm has its own database with only this book. Every arm runs with the reranker off (the base stack's default) and on.
- **Machine:** the laptop, for all arms. No timing is reported as a result.
- **Check of the setup:** arm B without the reranker should give the published 90.4% Hit@5 for this text (e2e-real-model.md, "HTML version of the book"), within 1 point. If not, the run is invalid until the difference is explained.

## Arms

| Arm | What changes |
|---|---|
| B | nothing: today's pipeline |
| T1 | the section path is put in front of the chunk for the embedding only |
| T2 | the section path is part of the chunk's text everywhere: embedding, keyword search, reranker |
| N | B's top 5 hits, plus the chunk before and after each in the same section |
| N-same | hits with their neighbours, best first, as many as fit in the characters of B's top 5 (at least one hit) |
| B-long | B's ranking, as many chunks as fit in the characters of N (at least 5) |

The section path (for example `Quyển I > Phần III > Chương X: Nhà Trần (Thời kỳ thứ ba)`) is what the app stores with each chunk. The answer prompt already shows it above each passage, so only the search can gain from it. The book title is not added: it is the same for every chunk of a book.

For N, N-same and B-long a question counts as a hit when the evidence is in the chunks passed. N passes more text than B, so N against B shows only that more text holds more. The fair tests are **N against B-long** (same size, larger) and **N-same against B** (same size as today).

## Reported

- Hit@5 and Recall@5 per arm, and paired differences with 95% bootstrap intervals (10,000 resamples of questions, seed 416). Hit@1 for B, T1 and T2 as a secondary figure.
- Prompt size: characters, and tokens of the full answer prompt with the tokenizer of the shipped answer model, at 5 hits and at the app's 6. Share of prompts that leave less than 512 tokens for the answer in the app's 8,192.
- How often a chunk depends on text elsewhere (descriptive): blind questions with a proper name that is in none of its gold chunks, and whether that name is in the section path, a neighbouring chunk, or only elsewhere in the book.

## Decision rules

1. **Section title.** Adopt T1 or T2 only if, on the 208 questions without the reranker, its Hit@5 minus B's has an interval above 0, the difference with the reranker is not negative, and no interval in either set lies wholly below 0. If both pass, take the higher Hit@5; on a tie take T1, which leaves the keyword index and the refusal cut-off alone. T2 changes the reranker's scores, so adopting it needs the refusal cut-off measured again first.
2. **Neighbours.** Adopt only if N beats B-long, or N-same beats B, with an interval above 0 on either set in the reranker setting that ships by default (off), and neither of its two sets has an interval wholly below 0 for the same comparison. A win on the 40 questions alone is marked exploratory and leads to a follow-up, not to a change.
3. Otherwise: not adopted. Both changes have a standing cost (every stored book embedded again; a longer prompt), so "no clear gain" means keeping today's pipeline.

Limit known now: B starts near 90%, so with 208 questions only a gain of about 3 points or more can be told from chance.
