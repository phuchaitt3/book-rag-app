# Runbook

One entry per alert in [alerts.yml](alerts.yml). Targets: [slo.md](slo.md). The local stack: `docker compose -f compose.yaml -f compose.observability.yaml up -d`, then Prometheus at http://127.0.0.1:9090 and Grafana at http://127.0.0.1:3001 (dashboard "Book RAG"). API logs are JSON with a request ID; the `X-Request-ID` of a failing request finds its log lines (`docker compose logs api`).

## ChatAvailabilityFastBurn

**Symptom.** Page. Chat requests answer 5xx, or end in an error in place of the answer, fast enough to spend 2% of the monthly budget in an hour.
**Likely causes.** The database is down (also `ReadinessFailing`); the answer model (Ollama or a hosted provider) is down or out of memory; an API deploy broke the chat route.
**Checks.** Dashboard panels "Chat error rate" and "Answers that ended in an error"; if the second one rises, go on with [AnswerModelFailing](#answermodelfailing). `curl -s 127.0.0.1:8000/readyz`. `docker compose logs api --since 15m` for the stack trace behind the 500s. `curl -s $OLLAMA_URL/api/tags` for the model server.
**Fix.** Restore the dependency that fails (restart the database or model server). If a deploy caused it, roll back to the previous image. Confirm the 5m error rate returns to zero before closing.

## ChatAvailabilitySlowBurn

**Symptom.** Ticket. A lower error rate (6x budget burn over 6 hours) that would exhaust the budget in 5 days.
**Likely causes.** An intermittent failure: a flaky model server, a rare input that raises, connection pool exhaustion.
**Checks.** Same as the fast burn; group the 5xx by time and look for one repeated message in the logs.
**Fix.** Fix the repeated error, with a regression test. If it is a dependency, add or tune its timeout and retry.

## ChatLatencyFastBurn

**Symptom.** Page. Most chat answers take over 30 s (the benchmark's p90 is 13.2 s with the reranker).
**Likely causes.** The answer model was unloaded and is loading (cold start 22 s for the 3B model, 127 s for the 7B, see serving-latency.md "Cold start"); the 7B model and the embedder swap on a small GPU (about 47 s per switch); the reranker is slow or hanging.
**Checks.** Dashboard panel "Retrieval latency by stage": if `rerank` or `embed` is slow the cause is before the model. `ollama ps` for what is loaded. `nvidia-smi` for GPU memory.
**Fix.** Use the 3B model (`LLM_MODEL=qwen2.5:3b-instruct`) or turn the reranker off (`RERANKER_PROVIDER=none`) on a 6 GB card; raise `OLLAMA_KEEP_ALIVE`; warm the model with one request after a restart.

## ChatLatencySlowBurn

**Symptom.** Ticket. A smaller share of slow answers (6x budget burn over 6 hours).
**Likely causes.** Idle spells that let the model unload (the default keep-alive is 5 minutes), long passages, a shared GPU.
**Checks.** Does slowness follow idle gaps? Compare the stage histograms with the benchmark.
**Fix.** Longer keep-alive. If the target no longer fits the hardware, change it in slo.md with a new measurement, not by silencing the alert.

## ChatFirstTokenSlow

**Symptom.** Ticket. Over 30% of model answers need more than 20 s before the first token (SLO 5; benchmark p90: 11.88 s with the reranker, 8.93 s without). Abstained replies are not counted.
**Likely causes.** The model is loading after an idle spell or a GPU swap (cold start 22 s for the 3B model, 127 s for the 7B); retrieval is slow (`RetrievalSlow` fires too); the model reads very long passages.
**Checks.** Dashboard panels "First token latency" and "Retrieval latency by stage": retrieval time plus about 8 s of model reading is the normal floor. `ollama ps`; `nvidia-smi`.
**Fix.** As `ChatLatencyFastBurn`: smaller model, reranker off on a 6 GB card, longer `OLLAMA_KEEP_ALIVE`, warm the model after a restart.

## RetrievalSlow

**Symptom.** Ticket. Over 30% of questions need more than 5 s before the citations (benchmark p90: 2.97 s with the reranker, 0.16 s without).
**Likely causes.** The reranker is slow (depth 20 on CPU took about 58 s per question); the vector store or Postgres is slow or large; the embedder is swapping.
**Checks.** Dashboard panel "Retrieval latency by stage" shows which of `embed`, `search`, `rerank` grew.
**Fix.** Reranker on GPU or off; check database load and indexes; reload the embedding model. For a slow `search` stage, run `ANALYZE books; ANALYZE chunks;` (autovacuum does this in a running database, but not right after a restore or bulk load) and check that `EXPLAIN` of the keyword search shows `Index Scan using ix_chunks_bm25` ([lexical.py](../../apps/api/src/book_rag_api/lexical.py)); any other scan of `chunks` scores it row by row (#461).

## RerankerFallbackRateHigh

**Symptom.** Ticket. Over 10% of questions were answered in the fused order because the reranker failed. Users see no error, only lower ranking quality.
**Likely causes.** The TEI reranker container is down, still downloading its model on first start, or crash-looping (the tokenizer panic noted in `compose.reranker.yaml`, #198).
**Checks.** The `reason` label of `rerank_fallbacks_total` (query `sum by (reason) (rate(rerank_fallbacks_total[15m]))`); `docker compose logs reranker`.
**Fix.** Restart the reranker; if it panics on its volume, follow the recovery steps in `compose.reranker.yaml`. If the reranker is not wanted, set `RERANKER_PROVIDER=none` so the fallback stops being counted.

## ReadinessFailing

**Symptom.** Page. `/readyz` answers 503: the database does not answer.
**Likely causes.** The database is down, unreachable, out of connections, or out of disk.
**Checks.** `curl -s 127.0.0.1:8000/readyz` (the body says `database: down`); `docker compose ps db`; database logs.
**Fix.** Restart or restore the database; check its disk and connection limit. Liveness (`/healthz`) stays 200 on purpose, so do not restart the API for this.

## ApiTargetDown

**Symptom.** Page. Prometheus cannot scrape the API (`up == 0`).
**Likely causes.** The API process is down or crash-looping; its port is not reachable from Prometheus; the scrape target in `prometheus.yml` is wrong.
**Checks.** `curl -s 127.0.0.1:8000/healthz`; the Prometheus "Status, Targets" page for the scrape error; `docker compose ps api`.
**Fix.** Start or fix the API; correct the target address. Alerts based on API metrics stay silent while the target is down, so treat this one first.

## IngestionUploadErrors

**Symptom.** Ticket. More than 20% of `POST /books` uploads answer 5xx. Jobs stuck after the upload are `IngestionStuck`.
**Likely causes.** Object storage (S3) or the database is unavailable; the file store is full.
**Checks.** API logs for the 5xx. For stuck jobs, ask the database: select the rows of `ingestion_jobs` whose status is not a final one (status names in `apps/api/src/book_rag_api/models.py`), oldest first, and call `GET /ingestion-jobs/{job_id}` on them.
**Fix.** Restore the dependency; re-upload the failed books. Books that were accepted need nothing: a worker finds unfinished jobs by itself and queues them again. Redis being away does not cause this alert, because uploads are accepted without it.

## IngestionStuck

**Symptom.** Ticket. The oldest queued job has waited over 15 minutes (`ingestion_oldest_queued_age_seconds`), or a job has been running over an hour (`ingestion_oldest_running_age_seconds`). Dashboard panel "Ingestion queue depth" shows the counts by status.
**Likely causes.** No worker is running, or it cannot reach the database or Redis; the embedding model is down so every job stalls; many books wait and the workers cannot keep up; a very large book.
**Checks.** `docker compose ps` and the worker logs; select the non-final rows of `ingestion_jobs` (status names in `apps/api/src/book_rag_api/models.py`) oldest first, or call `GET /ingestion-jobs/{job_id}`. `docker compose exec redis redis-cli llen ingestion` counts the messages that wait in Redis. More `queued` rows than messages for over a minute means that no worker is repairing the queue: look for `the repair pass failed` in the worker logs. If the gauges are missing from `/metrics`, the API could not read the table (see `ReadinessFailing`).
**Fix.** Start the worker; restore Redis or the embedder. Nothing has to be queued by hand, also when Redis has lost its data: a running worker sends waiting jobs again within about half a minute, and returns a job left `running` by a crash after about a minute. If books only wait their turn, they are not lost and do not fail; more workers help only when the embedder has room ([worker-concurrency.md](worker-concurrency.md)). A large book that is still progressing is not stuck: check its `stage` before acting.

## VectorIndexOutOfStep

**Symptom.** Ticket. Three checks in a row found books whose vectors in Qdrant differ from Postgres and could not put them right (`vector_index_books_out_of_step`). Answers about these books can miss passages.
**Likely causes.** Qdrant answers but refuses writes, for example because its disk is full; a fault with one book.
**Checks.** `docker compose logs worker --since 15m` and look for `could not check the vectors of book`: the line names the book and the error. `docker compose logs qdrant --since 15m` and the free space of its volume.
**Fix.** Give Qdrant room or restart it. The next check, at most 5 minutes later, repairs the books. To check at once: `docker compose exec worker python -m book_rag_worker.vector_check`. If Qdrant's data is damaged, delete its volume: Postgres holds every vector, and the check fills an empty Qdrant again.

## VectorIndexCheckStale

**Symptom.** Ticket. No check of the vectors has finished for over 30 minutes (`vector_index_check_age_seconds`), so a gap in Qdrant would go unnoticed.
**Likely causes.** Qdrant is down (questions then fail too); no worker is running; Redis is down, because the check takes its turn and leaves its result there; a first fill of a large Qdrant is still going on.
**Checks.** `docker compose ps`. In the worker logs: `the check of the vectors did not finish` gives the reason, and `vectors checked in` marks a finished one.
**Fix.** Restore what is down; a running worker checks again within 5 minutes. A first fill needs nothing: it took about 3 minutes for 200,000 chunks ([ADR 0020](../adr/0020-vector-search-in-qdrant.md)).

## HostedEmbedderDown

**Symptom.** Ticket. The last three or more requests to Cloudflare failed (`hosted_embedder_failures_in_a_row`), so the local model embeds books and questions. Search works, but a new book takes far longer: 291 s instead of 2.6 s for 8 pages on the ARM test machine.
**Likely causes.** A wrong or expired key; the free amount of the day is used up; Cloudflare is down or cannot be reached.
**Checks.** The API and worker logs give the reason after `hosted embedder failed`. Status 401 or 403: the key or the account ID. Code 3036: the free amount of the day. `no usable reply`: the network or an outage.
**Fix.** For the key: make a new one, put it in `.env` and run `docker compose up -d`. The other two pass by themselves. The number goes back to 0 with the first request that works, so ask a question to check. If it lasts and many books wait, hold back new uploads.

## AnswerModelFailing

**Symptom.** Page. Readers get the citations and then an error. Either the answer model's service refused the last question (wrong key, used-up limit), or the last two or more questions got no whole answer (`chat_answer_failures_in_a_row`).
**Likely causes.** By the `reason` label. `refused`: a wrong or expired key, a model name the service no longer has, or a request it does not accept. `limit`: the limit of the day or the spending limit is used up. `no_reply`: an outage at the service, no network, or a local model server that is down or too slow. `other`: a fault in the app.
**Checks.** `docker compose logs api --since 1h` and look for `model failed while streaming an answer`: the end of its stack trace has the service's own words, for example `answer model replied 401`. `model stream timed out` means that it was too slow. For Groq, the status page and the usage page of the account.
**Fix.** For a key or a model name: correct it in `.env` and run `docker compose up -d`. A used-up limit comes back by itself, after a day at the latest for a daily one. For an outage: wait, or set another model service in `.env`. **Then ask a question.** The alert ends with the next whole answer, but also when the API restarts, because the count starts again at 0; so its end alone does not prove the repair.

## Filling Qdrant from Postgres

Not an alert. Start Qdrant, then run `docker compose exec worker python -m book_rag_worker.vector_check --full`. It compares the ids of every finished book, where the regular check compares only their number. It says how many books it put right and exits with 1 if any is left, or if another check is running.

## Moving an existing stack to Qdrant

Not an alert. Search runs only in Qdrant since migration 0012 (#625). A stack that already searched vectors and keywords in Qdrant (the default before that) has nothing to prepare: `docker compose up -d --build`. The words are made by the same rules as before, so what Qdrant holds stays valid.

A stack that searched in Postgres (`KEYWORD_STORE` or `VECTOR_STORE` was `postgres`), or has books from before keyword search moved (ADR 0023), has books that Qdrant's collection `chunks_words` does not hold. Fill it first with the last version that searches both ways, commit `4ccef4c`, so that no question fails:

1. `git checkout 4ccef4c`, then start it searching as before: `KEYWORD_STORE=postgres docker compose up -d --build` (with vectors in Postgres, `VECTOR_STORE=postgres` instead).
2. Fill the collection, and repeat until it exits with 0: `docker compose exec -e KEYWORD_STORE=qdrant worker python -m book_rag_worker.vector_check --full`. On the laptop in night mode, 20,000 chunks took 77 s.
3. Check out the new version, remove `KEYWORD_STORE` and `VECTOR_STORE` from `.env`, and run `docker compose up -d --build`. Then compare once more: `docker compose exec worker python -m book_rag_worker.vector_check --full`.

Without steps 1 and 2 nothing is lost either: the worker fills the collection by itself, with the regular check (every 5 minutes), and until a book's turn comes, questions about it get "search is unavailable".

## Removing the extra graph links for words

Not an alert. Needed once for a stack whose collection `chunks_words` was made before [#642](https://github.com/phuchaitt3/book-rag-app/issues/642): Qdrant there keeps extra links for every common word, which make a search by meaning over a large chat cost about 3 times more processor time ([measured](../benchmarks/qdrant-keyword.md#why-case-c-fell-from-10-to-5)). Nothing breaks without this step. A new collection needs nothing.

After `docker compose up -d --build`:

```sh
docker compose exec worker python -c "
from qdrant_client import QdrantClient, models
from book_rag_api.vector_index import COLLECTION, WORDS, WORDS_INDEX

qdrant = QdrantClient(host='qdrant', prefer_grpc=True, timeout=600)
qdrant.create_payload_index(COLLECTION, WORDS, field_schema=WORDS_INDEX, wait=True)
qdrant.update_collection(COLLECTION, hnsw_config=models.HnswConfigDiff(ef_construct=65))
"
```

The first call changes the setting of the words index in place. That alone leaves the links that are already built, so the second raises a graph setting from 64 to 65, which makes Qdrant build every graph again ([Qdrant's way to rebuild](https://qdrant.tech/documentation/manage-data/indexing/)). The command returns before the rebuild ends. It has ended when this prints `green`:

```sh
docker compose exec worker python -c "from qdrant_client import QdrantClient; from book_rag_api.vector_index import COLLECTION; print(QdrantClient(host='qdrant', prefer_grpc=True).get_collection(COLLECTION).status.value)"
```

**Meanwhile** questions are answered as before. Tried on a throwaway collection of 25,000 synthetic chunks on the laptop in night mode: both kinds of search kept answering, with no error and no short result, and the graph files went from 5.9 to 1.4 MB within about 30 s. Not measured: how much slower searches are during the rebuild, and how long it takes for a large collection.

A new fill from Postgres would also remove the links, but until a book's turn comes, questions about it get "search is unavailable".

## Removing the old Qdrant collection

Not an alert. A stack from before ADR 0023 still holds its vectors a second time, in the collection `chunks`. Nothing reads it. Once you will not go back to such a version, delete it (this cannot be undone):

```sh
docker compose exec api python -c "from qdrant_client import QdrantClient; print(QdrantClient(host='qdrant', prefer_grpc=True).delete_collection('chunks'))"
```

It prints `True`. `chunks_words` is not touched.

## Going back to a version that searches in Postgres

Not an alert. With the new version still checked out:

1. `docker compose stop api worker`: the new code needs what the next step removes.
2. `docker compose run --rm migrate alembic downgrade 0011`. It works out the words of every chunk and builds the keyword index again, so it takes long on a large database (64 s for 20,000 chunks on the laptop in night mode).
3. `git checkout 4ccef4c` and `docker compose up -d --build`. To search in Postgres, set `KEYWORD_STORE=postgres` (keywords) or `VECTOR_STORE=postgres` (both).

Postgres holds every vector. It has no vector index since migration 0011, so it compares every chunk of the chosen books: exact, and about 0.2 s (median) for ten books of 2,500 chunks, but at 5 searches a second they piled up at times and took over 1 s ([measured](../benchmarks/qdrant-compare.md#why-postgres-misses-and-what-that-says-about-the-fix)).

## Upgrading a database to migration 0011 (no vector index in Postgres)

Not an alert, and nothing to prepare: the section on moving to Qdrant above covers it. The vectors stay; only the index goes, and its disk space is free at once. Dropping it waits for running searches and holds up new ones for that moment.

A version from before this migration needs the index. While this version is still checked out, rebuild it with `docker compose run --rm migrate alembic downgrade 0010`, then start the old version. Uploads wait meanwhile. The build took about 1.5 minutes at 200,000 chunks and 10 at 1 million with `maintenance_work_mem` at 10 GB; with the default of 64 MB it takes much longer, so raise it first on a large database (`ALTER DATABASE bookrag SET maintenance_work_mem = '2GB'`, and `RESET` it afterwards).

## Upgrading a database to migration 0010 (upload queue in Redis)

Not an alert. Stop the old workers first, then run the migration and start the new API and worker with `REDIS_URL` set. The migration removes the old queue's tables. Books that were waiting are not lost: their job rows stay, and the new worker queues them within about half a minute. To go back, run `alembic downgrade 0009` and start the old worker with its `init` command; books still waiting at that moment must be uploaded again.

## Upgrading a database to migration 0009 (keyword search on pg_textsearch)

Not an alert. The database needs the image in [infra/db](../../infra/db/Dockerfile) (`pg_textsearch` preloaded): `docker compose up -d --build` builds it and runs the migration on the existing data; no book is uploaded again. Uploads wait while the index builds (about 30 s at 20,000 chunks on the laptop); searches by the old API fail once its tables are dropped, so restart the API with the new code at the same time. `alembic downgrade 0008` restores the old layout from the stored text. Migration 0012 removes this index again, but the image is still needed.

