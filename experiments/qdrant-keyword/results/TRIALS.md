# Trials of PREREG-618 (2026-12-28)

Trial runs look for bugs, give the run time and settle the low-memory choice. They give no result on speed.

| Trial | Where | Outcome |
|---|---|---|
| 1. All steps at 20,000 chunks | Kaggle CPU, 21 min | passed ([results-smoke20k.json](results-smoke20k.json)) |
| 2. Quality (limit 6) | laptop | met: hit@5 Qdrant minus Postgres +1.0 without the reranker, 0.0 with it, 208 questions ([quality.json](quality.json)) |
| 3. Fill only, 1 million chunks | Kaggle CPU, 61 min | filled with the default settings, so all full runs use them ([results-fill-1m.json](results-fill-1m.json)) |
| 4. Word pairs in the test data | both of the above | 22,172 different pairs in the first 392 test chunks, against 48,160 in the real book's 392 |

- **Trial 4:** the test data has fewer different pairs than the real book, which flatters the memory of both
  searches. The result page says so. Its chunks also hold fewer pairs in all (37,413 against 87,467).
- **Qdrant build:** the gnu release of 1.21.0 needs GLIBC 2.43 and does not start on the test machine, so the runs
  use the static musl release of the same version. The app ships the Docker image.
- **Fixed after trial 1:** the Qdrant keyword index size counted the whole storage. It is empty in
  `results-smoke20k.json`; the fill of trial 3 has the corrected figure.
