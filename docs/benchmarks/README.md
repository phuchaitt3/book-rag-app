# Benchmarks

Measured results for retrieval and answering. Each note links the script that produced it and the command to rerun it.

- [viquad-retrieval.md](viquad-retrieval.md): v1 against v2 retrieval on UIT-ViQuAD2.0, with v1's reworded questions.
- [book-retrieval.md](book-retrieval.md): the same arms on the app's own chunks of one book (Việt Nam sử lược, Quyển I), with generated questions. Includes the fusion-weight test (#180): equal weights stay.
- [e2e-real-model.md](e2e-real-model.md): one real run of the app on a PDF, with and without the reranker, last repeated with the pg_textsearch keyword search (#461, 208 questions: Hit@5 89.4% off, 94.7% on), with keyword search times for small and mid-size users at 20,000 chunks.
- [chunk-overlap.md](chunk-overlap.md): how often neighbouring chunks share no text (#414): 29% of boundaries in six books; the rule is kept; #417 tested the alternative and found no gain.
- [far-context.md](far-context.md): section titles in the indexed text, and passing on the chunks next to each hit (#416): neither is adopted (208 questions; 40 more are exploratory).
- [retrieval-settings.md](retrieval-settings.md): candidates, fusion `k`, rerank depth, chunk size and chunks passed, tuned as a set (#417): every value stays (208 questions), with tokens, price and response time for each.
- [retrieval-gap.md](retrieval-gap.md): why the app is below the benchmark (the full-text leg).
- [fts-options.md](fts-options.md): ways to fix the full-text leg (#204): BM25 in Postgres matches the benchmark; its latency cost.
- [agent-eval.md](agent-eval.md): a tool-using agent over the MCP tools against single-shot chat on 40 two-part questions (#243): no measurable gain (45.0% against 42.5% both-hit); a larger k does better (65.0%).
- [langgraph-agent.md](langgraph-agent.md): the same agent as a LangGraph graph and as a plain loop (#350, 40 questions, two models): identical answers, 71 lines of our own code against 52, so LangGraph is removed; says when it would be worth it.
- [abstain.md](abstain.md): abstaining on questions the book does not answer (#222): the default reranker cut-off 0.6929 (#428, read first) refuses 80.9% of 68 unanswerable (70.0 to 88.5) and wrongly refuses 4.8% of 104 answerable test questions (2.1 to 10.8); older results, on [the history page](abstain-history.md), quote 0.2557; the fused score is a weak signal.
- [pgvector-scale.md](pgvector-scale.md): vector and keyword search at 200,000, 500,000 and 1 million chunks (#418): chats over books of 1,000 chunks meet every target to 500,000 (4 copies, 300 searches per case); ten books of 2,500 chunks miss recall already at 200,000 (0.900 to 0.912 against 0.95).
- [qdrant-compare.md](qdrant-compare.md): Qdrant against pgvector at the same sizes (#491, 2 runs, 1,500 searches per case): Qdrant met every target, Postgres missed one at each size, only in chats over ten books of 2,500 chunks; the app's own search was then tested too (next line) and Qdrant is the default since #561.
- [qdrant-ships.md](qdrant-ships.md): the app's own Qdrant search at the same sizes (#561, 2 runs per size, 1,500 searches per case): every target met, with a p95 of at most 146 ms and a mean recall of at least 0.991, so Qdrant becomes the default; the keyword search in Postgres now sets the pace.
- [qdrant-keyword.md](qdrant-keyword.md): keyword search in Qdrant against Postgres at 200,000 and 1 million chunks (#618, 2 runs per size): fails the limits set in advance, so it stays in Postgres; much faster for ten books of 1,000 chunks, not for ten books of 2,500.
- [index-settings.md](index-settings.md): two Postgres settings for chats over ten large books (#521, 2 runs per size, 1,500 searches per case): both meet every target at 200,000 and 500,000 chunks, neither at 1,000,000, so none ships by the rule; the owner then chose Qdrant (#561).
- [load-test.md](load-test.md): load test of the API and ingestion with fake providers on one laptop (#227): chat holds its SLOs to 160 chat plus 160 reading users, then the one API process is the first bottleneck; one worker ingests about 2 small PDFs a second; a limit of 4 answers in progress turned 80 to 92% failed questions under overload into quick refusals (#408).
- [uploads-and-questions.md](uploads-and-questions.md): how long questions wait while a book is uploaded (#515, one laptop graphics card): 1 chunk per embedding request instead of 32 cuts the p95 wait at the embedder from 12.2 to 0.6 s (69 and 56 questions) at the same speed; with the answer model on the same card, 21 of 159 questions still fail (one round).
- [upload-limit.md](upload-limit.md): how long a second user's book waits behind one user's 20 books (#550, fake models, 3 runs each): 16.0 s without the limit on unfinished books, 3.2 s with it.
- [queue-compare.md](queue-compare.md): the upload queue in Postgres against Redis (#419): Postgres as the app has it held 50 jobs a second in every repeat, Redis 400; a separate Postgres server helps only if its commits do not wait for the disk. The Celery queue the app now ships held 200 in three of three repeats, on another machine (#502).
- [embedding-servers.md](embedding-servers.md): which server should embed many books at once (#579): plan fixed, vectors of llama.cpp's server and of 32-bit and 8-bit model files match today's (208 questions), timing not run yet.
- [vllm-3b.md](vllm-3b.md): Ollama against vLLM again, with a 3B model instead of 0.5B (#677): on one T4, one round, Ollama served 1.9 times the requests and 2.2 times the output tokens per second at 16 in flight (n = 208 each); why vLLM was so slow is unknown.
- [vllm-memory.md](vllm-memory.md): how many requests at once fit in graphics memory with Ollama and with vLLM (#670): on one T4 with a 3B model, vLLM held 96, Ollama 64 (4,096 tokens each) or 32 (8,192); none was fast enough to use.
- [cache.md](cache.md): what a cache of question vectors, search results or whole answers would save (#513, 208 questions, one PC, no reranker): none pays at 10% repeated questions; whole answers pay from 12.5%, or from 65% when the model server still remembers the prompt; matching similar wording by a cut-off alone is unsafe (1 of 105 wrong even at 0.99).
- [judge.md](judge.md): an LLM-as-judge for answer quality on a local model (#244): repeatable (96% identical scores on rerun) but UNVALIDATED until a human fills in the 40-row labelling sheet.
- [local-answer-model.md](local-answer-model.md): a better answer model for rare local use (#287): a screen on 12 questions, one book. `qwen3:4b-instruct` 10 right, the 0.5B default 5; it fits a 6 GB card next to the embedder. Its speed at full clock is not measured. Also: which hosted services are still free.
- [hosted-answer-model.md](hosted-answer-model.md): which model on Groq's free plan should write the hosted copy's answers, with which settings (#391): plan and pass rule fixed for four arms and 124 questions, not run yet.
- [set-local-cost.md](set-local-cost.md): the extra `SET LOCAL` statement in vector search costs one round trip (#93).
- [scan-e2e.md](scan-e2e.md): a PDF with text and scanned pages through upload, Tesseract, ingestion and chat (#341): all 6 scanned pages read; a citation gives the page where its passage starts. Not an accuracy measurement.
- [kubernetes.md](kubernetes.md): does the app run on Kubernetes (#512)? Yes: ten checks (growing, shrinking, a lost copy, updates, waiting books), each passed three times, with fake models on one machine. Not needed now.
- [scaling.md](scaling.md): which signal should add a copy (#512): processor use for the API (recovered 5 to 55 s after an eightfold jump, with fewer copies than a rule on answers in progress), waiting books for the worker. Fake models, three repeats.
- Guardrails (#666): a 0.6B safety model on [questions](../../experiments/guardrails/results/heldout-tables.md) (blocks 97.4% of unsafe ones in English and 94.9% in Vietnamese, 156 each; wrongly blocks 1.0% and 1.7% of 300 ordinary ones) and on [answers](../../experiments/guardrails/results/heldout-answers-tables.md) (blocks 38.0% and 28.0% of 150 unsafe ones, wrongly blocks 0.7% of 150 safe ones). Decision: filter questions only; not in the app yet.

## Local Ollama (#304)

Benchmarks #287, #152 and #291 use a local Ollama with `qwen2.5:3b-instruct`, `qwen2.5:0.5b-instruct` and `bge-m3`. No Ollama is installed on the host; use the official image, pinned by digest (Ollama 0.40.17 at the pin), with models in the named volume `ollama-bench-models`. Keep at least 20 GB free on C:.

Start (holds the machine-wide GPU lock until the container stops; run it in the background):

```
python ~/claude-config/scripts/gpu_run.py hold --wait --purpose ollama -- docker run -d --gpus all --name ollama-bench -p 127.0.0.1:11434:11434 -v ollama-bench-models:/root/.ollama ollama/ollama@sha256:ccc42bcd3d5fcf7ab0d532b300382154e1a4da56fc666bdb313b78ebdd912754
```

Pull the models once (they stay in the volume), then check:

```
docker exec ollama-bench ollama pull qwen2.5:3b-instruct
docker exec ollama-bench ollama pull qwen2.5:0.5b-instruct
docker exec ollama-bench ollama pull bge-m3
curl http://localhost:11434/api/tags
```

Stop when no task needs it (never `-v`; the volume keeps the models):

```
docker rm -f ollama-bench
```

## Checklist for a test set

Each item answers a failure seen here or a common one in RAG evaluation (standard: standards/rag-retrieval-eval-without-benchmark, checked 2026-11-09).

1. **No query in what it is searched against.** A query, and the question it was written from, must not be in any index the run searches, unless that variant is labelled as a leaky reference and kept out of comparisons. Each query records its source; the script checks before any model runs and stops on a leak (#175). Why: v1 tested reworded questions against an index that still held their originals, which scored 72% Hit@5 against 24% without them (#173).
2. **No shared generator.** Questions used to test an index built from generated questions come from a different model, or from people.
3. **Questions that do not copy the text.** Include questions written without seeing the passage; questions written while reading it favour keyword search (#173).
4. **Enough questions to separate the designs.** 100 questions give intervals of about ±8–10 points; report 95% bootstrap intervals and paired differences.
5. **Numbers only in the repository.** Dataset text and anything derived from it stay out of git unless the licence allows it.
