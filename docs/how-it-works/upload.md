# Upload a book

Part of [how it works](README.md). The upload request ends within moments; the slow work happens afterwards in the worker.

```mermaid
sequenceDiagram
    participant B as Browser
    participant A as API
    participant S as File store
    participant D as Postgres
    participant Q as Redis
    participant W as Worker
    participant E as Embedder
    participant V as Qdrant
    B->>A: PDF
    A->>S: save the file
    A->>D: record the book and a waiting job
    A->>Q: message with the job number
    A-->>B: book and job number
    W->>Q: take the message
    W->>D: mark the job as running
    W->>S: read the PDF
    W->>W: read pages, cut into chunks
    W->>D: store chunks (no vectors yet)
    loop each chunk
        W->>E: chunk text
        E-->>W: vector
        W->>D: store the vector
    end
    W->>V: copy the vectors
    W->>D: mark the job succeeded
    loop every 2 seconds
        B->>A: how far is the job?
    end
```

## In the API

1. **Check the user and the file.** A user with 3 books waiting or being processed is refused with 429 ([why](running-and-scaling.md#two-limits-on-questions-one-on-uploads)). The file must be a readable PDF of at most 50 MB and 1,000 pages.
2. **Save it, record it, queue it.** The PDF goes to the file store; the book and an ingestion job go to Postgres together. At this point the user's unfinished books are counted once more, one upload per user at a time, so uploads sent at the same moment cannot share the last place; a PDF refused here is deleted again. Then a message with the job's number goes to the queue in Redis.
   - The job's record in Postgres decides, and the message only tells a worker to look at it. The two stores can disagree, for example after a power cut, and then one of them has to be right ([ADR 0019](../adr/0019-celery-and-the-job-row-decides.md)).
   - If Redis is away, the upload is accepted all the same, after at most 2 seconds. A worker finds the waiting job later.
3. **Reply at once.** Processing takes minutes, so a request that waited for it could time out, and an API restart would lose the work.

The page then asks for progress every two seconds and shows pages read and chunks embedded.

## In the worker

1. **Take the job.** A worker takes the next message and looks at the job's record. If the job is not waiting any more, it drops the message, so a message that arrives twice does no harm.
   - Each job runs in a process of its own, so a book that crashes the process does not take the worker down.
   - While it runs, the job holds its book through a key in Redis that expires unless it is renewed. That keeps two jobs for one book apart, and it shows others that the job is alive.
2. **Read the text.** Sections come from the PDF's bookmarks; without bookmarks the whole book is one section ([#403](https://github.com/phuchaitt3/book-rag-app/issues/403)).
3. **Read scanned pages.** A page counts as a scan when it has under 50 characters of text *and* images cover more than half of it. Both must hold, so a nearly blank page is not mistaken for a scan.
   - Tesseract, inside the worker, reads those pages by default. A vision model or no reader are the other settings ([comparison](../benchmarks/page-readers.md)).
   - Each page is saved as soon as it is read, so a retry does not read it again.
   - A page that cannot be read is skipped and the book continues. The reader is not told yet ([#406](https://github.com/phuchaitt3/book-rag-app/issues/406)).
4. **Cut into chunks.** Whole sentences are added until the next would pass 1,200 characters. A longer single sentence is cut between words.
   - A chunk never crosses into another section, and it remembers its section and page. That is what makes citations possible.
   - The next chunk repeats the last whole sentences that fit in 150 characters, so "This is why it failed" keeps the sentence before it. If the last sentence is longer than that, nothing is repeated ([how often](../benchmarks/chunk-overlap.md)).
5. **Store the chunks.** They replace whatever an earlier attempt left, so a rerun makes no duplicates. The keyword index covers them from this moment.
6. **Embed them.** Chunks go to the embedder one per request, and each vector is saved before the next chunk is sent. Questions use the same embedder and wait for the request in front of them, so a request is kept short ([ADR 0017](../adr/0017-one-chunk-per-embedding-request.md)).
   - Changing the embedder means embedding every stored book again, because vectors from two models cannot be compared. The app has no command for that and does not notice a mix: today each book must be uploaded again.
7. **Copy the vectors to Qdrant,** where questions search them. Postgres keeps every vector, so Qdrant can always be filled again ([ADR 0020](../adr/0020-vector-search-in-qdrant.md)).
   - The worker compares which chunks each store holds, writes the missing ones and removes old ones. A copy that was interrupted therefore goes on where it stopped.
   - At the end it counts. A Qdrant that lost its data halfway would confirm the later writes all the same.
   - With keyword search in Qdrant switched on ([under test](../adr/0022-keyword-search-in-qdrant.md), off by default), each point also gets the chunk's search words, as Postgres makes them.
8. **Mark the job succeeded.** Only now can the book be asked about.

## When something fails

<!-- numcheck: ok: time limits set in the code, not measurements -->

| What happens | Result |
|---|---|
| A model server or the database is briefly unreachable | The job returns to the queue and is retried up to twice, waiting longer each time |
| Qdrant or the database goes away during the copy to Qdrant | The worker tries the copy again for up to 10 minutes. After that it counts as a failed attempt, and the next one embeds the book again |
| The PDF is unreadable, or no text is found in it, also after its scanned pages were read | The job fails at once with the reason |
| The worker is asked to stop | It has 20 seconds to finish; after that the job goes back to the queue |
| The reader deletes the book while it is processed | The worker stops at its next write to the database, such as the next page read or chunk embedded. Nothing of the book is left |
| The worker is killed | Another worker notices after about a minute without a sign of life and returns the job to the queue. It starts again from the beginning, and the pages already read are kept |
| Redis is away, or loses its data | Books in work go on. Waiting books are queued again from their records in Postgres once Redis is back |
| The job loses its worker again and again | It fails after three starts, so one bad book cannot take down worker after worker |
| Qdrant loses vectors later, or misses a delete | Every 5 minutes a worker compares Qdrant with Postgres and puts right what differs ([how](../operations/failure-modes.md#how-a-gap-in-qdrant-is-found)) |
| A running job makes no progress for an hour | It fails. A book that only waits its turn never fails for that, however long the queue is |

The workers repair the queue themselves: every 15 seconds one of them compares the job records with the messages and the keys in Redis, and puts right what does not match ([how](../operations/failure-modes.md#how-a-lost-job-is-found)).

**After a failed upload** the book stays in the list, but it cannot be asked about. There is no "try again" button: the reader deletes it and uploads the PDF again ([#552](https://github.com/phuchaitt3/book-rag-app/issues/552)).

**After a page reload** the progress display is gone, while the work goes on. The book list does not mark which books are ready; the reader finds out by asking, because the reply then says the book is not ready ([#551](https://github.com/phuchaitt3/book-rag-app/issues/551)).

Until its latest job succeeds, a book is refused for questions. Without that rule a half-embedded book would be searched as if it were complete, and could answer "not found" about something it contains. The tests behind this table are in [failure modes](../operations/failure-modes.md).

## Where to look in the code

`apps/api/src/book_rag_api/books.py` and `jobs.py`; `apps/worker/src/book_rag_worker/ingest.py`, `vector_copy.py`, `vector_check.py`, `worker.py`, `lease.py` and `repair.py`; `packages/rag/src/book_rag/parsing/pdf.py`, `reading/` and `chunking/chunker.py`; `apps/web/src/app/upload-form.tsx`.
