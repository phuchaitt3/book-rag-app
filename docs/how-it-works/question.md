# Ask a question

Part of [how it works](README.md). The answer is streamed: its sources appear first, then the text as it is written.

```mermaid
sequenceDiagram
    participant B as Browser
    participant A as API
    participant M as Embedder and reranker
    participant D as Postgres
    participant V as Qdrant
    participant L as Answer model
    B->>A: question, chosen books, recent messages
    A->>A: limits: this user, all answers in progress
    A->>D: are the books this user's, and ready?
    A->>M: question
    M-->>A: its vector
    par
        A->>V: search by meaning
        V-->>A: ids of the nearest chunks
        A->>D: load their texts, only this user's
    and
        A->>V: search by keyword
        V-->>A: ids of the best chunks
        A->>D: load their texts, only this user's
    end
    A->>A: merge the two lists
    opt reranker is on
        A->>M: question and the best 20 chunks
        M-->>A: scores
    end
    alt best chunk scores too low
        A-->>B: fixed "not found" reply
    else
        A-->>B: citations
        A->>L: instructions, chunks, recent messages, question
        L-->>A: words
        A-->>B: words, as they arrive
    end
```

## Before the search

1. **Limits.** A user may ask 30 questions a minute; beyond that the reply is 429. All users together may have 4 answers in progress; when those places are taken a question waits up to 3 seconds, then gets 503 "try again" ([why both](running-and-scaling.md#two-limits-on-questions-one-on-uploads)).
2. **The books.** A question covers 1 to 10 books. Each must belong to the user, and its latest upload job must have succeeded.

## Finding the chunks

1. **The search text.** The previous question is joined to the new one, so "and in chapter 3?" still finds something. Earlier answers are left out, because a long one would drown the question. A model that rewrites the question is still to be measured ([#347](https://github.com/phuchaitt3/book-rag-app/issues/347)).
2. **Two searches at once**, by meaning and by keyword, both in Qdrant, each returning up to 30 chunks over all chosen books:
   - **By meaning:** the chunks whose vectors are nearest the question's. It finds passages that say the same thing in other words. Up to 20,000 chunks in the chosen books, Qdrant compares all of them. Above that it uses an index that looks only at likely candidates, which is faster and misses few ([how few](../benchmarks/qdrant-ships.md#searches), [why 20,000](../../experiments/qdrant-ships/PREREG-561.md#small-books-a-trial-that-chooses-the-setting-before-any-full-run)). Qdrant knows no owners, so Postgres then loads the texts and drops any chunk that is not the user's. If Qdrant is away, or holds nothing of a finished book, the reply is 503 "search is unavailable": answering from keywords alone could say "not in the book" when it is.
   - **By keyword:** *BM25*, a formula in which a rare query word counts for more than a common one. It finds names, numbers and exact phrases. Pairs of neighbouring words count too, because a Vietnamese word is often two syllables ([ADR 0012](../adr/0012-bm25-design-comparison.md)). It runs in Qdrant; keyword search in Postgres stays as a setting to go back to ([ADR 0023](../adr/0023-keyword-search-in-qdrant-by-default.md)).
3. **Merge.** The two searches score on different scales, so only positions are used: a chunk earns 1 / (60 + its rank) from each list it is in (*Reciprocal Rank Fusion*). A chunk that both searches like beats one that only a single search likes.
4. **Rerank**, if a reranker is running. It reads the question together with each of the top 20 chunks and puts them in a new order. That is slower than comparing vectors, but finds the right chunk more often ([results](../benchmarks/e2e-real-model.md)). If it fails or takes over 10 seconds, the merged order is used ([ADR 0009](../adr/0009-reranker-local-tei-service.md)).
5. **Keep the best 6.** They become both the model's evidence and the citations.

## Answer, or say "not found"

If nothing was found, or the best chunk scores below a cut-off, the app sends a fixed reply without citations and does not call the model. This keeps the model from inventing an answer the book does not hold.

How well this works depends on the reranker, which is off by default:

- **Without it, the check is weak.** It refused 18 of 136 questions that the test book does not answer (13.2%, 95% interval 8.5 to 20.0). The other questions went to the model, which can then invent an answer. The merged score comes from positions only, so a chunk that both searches put first scores high even when it fits badly. This was measured before the keyword search was replaced, and not again since.
- **With it, the check is useful.** It refused 55 of 68 such questions (80.9%, 70.0 to 88.5), and wrongly refused 5 of 104 that the book does answer (4.8%, 2.1 to 10.8).

Reranked and merged scores are on different scales, so each has its own cut-off. Both results come from one book ([details](../benchmarks/abstain.md)).

## Writing the answer

- **What the model gets:** the instructions, the numbered chunks with section and page, the recent messages, and the question. It is told to use only the chunks and to cite them by number.
- **Book text and earlier messages are not trusted.** A PDF could contain "ignore your instructions", and a browser could send a made-up earlier answer. Both go in as marked data, with anything that imitates the app's own markers changed ([prompt injection](../security/prompt-injection.md)).
- **What a citation proves:** where to look, not that the answer is right.
  - The sources shown under an answer are all the chunks the model was given, usually six, including any it did not use. Each shows its number, book, section and page.
  - The numbers inside the text, such as [2], are written by the model. The app does not check that chunk 2 supports the sentence, or that the number exists. How often the citations are right is still to be measured ([#344](https://github.com/phuchaitt3/book-rag-app/issues/344)).
- **How it arrives:** one ordinary request whose reply stays open (*server-sent events*): `citations` once, `token` many times, then `done`. A one-way stream is enough, since the browser has nothing to add until the answer ends. *Stop* closes the connection, which also stops the model.

## Chat history

The server keeps no conversation. The browser tab holds it and sends the newest 6 messages, each cut to 1,500 characters, with every question.

- **Gained:** any copy of the API can answer any question, and an API restart loses no chat.
- **Lost:** a reload, another device or a different choice of books starts an empty chat, and a long chat forgets its beginning. Saved chats are [#397](https://github.com/phuchaitt3/book-rag-app/issues/397).

## When something fails

<!-- numcheck: ok: time limits set in the code, not measurements -->

| What is down | What the reader sees |
|---|---|
| Embedder | 503, "search is unavailable". There is no fallback to keyword search alone. On the server Cloudflare embeds, and the local model stands in when that fails, so both must be down ([ADR 0021](../adr/0021-hosted-embeddings-with-local-stand-in.md)) |
| Reranker | An answer, from the merged order |
| Answer model | The citations, then an error. A hosted model is first tried again (below). The same happens if the model sends nothing for 30 seconds or takes over 180 in all. These answers are counted by reason, and an alert tells the owner ([runbook](../operations/runbook.md#answermodelfailing)) |
| Redis | An answer. Each API process counts its own limits until Redis is back |

**Trying a hosted model again.** Too many requests this minute, a server error or a lost connection may pass, so the question is sent up to 3 times. The wait is the one the service asks for, or else a random one of up to 1 and then 2 seconds. A wrong key, a refused request or a used-up daily or spending limit is final and fails at once.

- **Only before the first word.** After it, a second try would repeat text the reader already has. An answer that breaks off ends in an error, never as if it were complete.
- **Only within 20 seconds,** so the first word can still arrive before the 30-second limit. A service that hangs uses that time up, so a hang is not tried again.
- **Cost:** a waiting question keeps its place among the answers in progress, so fewer others can start.
- **Checked against Groq (2026-12-27):** the limit per minute asked for waits of 6 and 12 seconds, and the third try was answered ([result](../operations/hosting.md#the-answer-model)). **Not seen yet:** a used-up daily limit. A wait of over 60 seconds is read as one, because a limit per minute clears sooner.

A model run through Ollama is not tried again.

## Where to look in the code

`apps/api/src/book_rag_api/routers/chat.py`, `retrieval.py`, `lexical.py`, `prompts.py`, `rate_limit.py`, `answer_slots.py` and `config.py` (the settings above); `packages/rag/src/book_rag/retrieval/` and `providers/`; `apps/web/src/app/chat.tsx`. The search and rerank numbers were tested together on one book, and none changed ([result](../benchmarks/retrieval-settings.md)).
