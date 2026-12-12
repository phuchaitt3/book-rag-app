# A scanned PDF through the whole app, with real Tesseract (#341)

2026-12-12, laptop (CPU OCR; Ollama 0.40.13 on the laptop GPU). This shows that the path works and what citation page numbers mean on it. **It is not an accuracy measurement** of the OCR, the retrieval or the answers (readers are compared in [page-readers.md](page-readers.md)).

## Input and settings

- A 10-page PDF built by [scan_e2e.py](../../experiments/pages/scan_e2e.py) from the public-domain pages of #271: 4 pages with a text layer (the proofread text) and 6 image-only pages (the scans). 2,318,669 bytes, sha256 `fb3700cd1d10142ab00bf5234dff66a8c0c75f30e53cc12a6620dc01e6f43d61`. No bookmarks, so the book is one section.
- Compose stack at app code `36319ff` with `PAGE_READER=tesseract` (the default was `none` then; #356 changed it to `tesseract`): Tesseract 5.5.0, `vie+eng`, pages rendered at 300 dpi. Embeddings `bge-m3`, answers `qwen2.5:0.5b-instruct`, no reranker.
- Raw output: [result.json](../../experiments/pages/results/scan-e2e/result.json).

## Result

| Measure | Result |
|---|---|
| Ingestion | succeeded, no error; 15 chunks |
| Pages flagged and read | 6 of 6 image-only pages; none of the 4 text pages |
| Seconds per read page (render, OCR, store) | 4.0 to 5.9, mean 4.8 (the first also holds the parse stage) |
| Whole job | 35.6 s with the embedding model loaded; 54.9 s on the first run |
| Chunk start pages | 15 of 15 match where the chunk starts in the page texts |

Each page's stored text is closer to its own source page than to any other page of the set, so reads are stored under the right page numbers.

## Citations over 8 questions

Each question is about one page (6 on scanned pages, 2 on text pages).

| The first citation | Questions |
|---|---|
| starts on the expected page | 3 of 8 |
| is a passage that covers the expected page | 7 of 8 |
| (any of the 6 citations covers the expected page) | 8 of 8 |

A citation carries the page where its passage **starts**. Passages cross page boundaries (10 of the 15 here), so the text that answers a question can be on the page after the cited one: in 4 of the 8 questions the first citation started one page early and ran into the expected page. This comes from chunking, not from OCR; a PDF with a text layer is chunked the same way. With 6 citations out of 15 chunks, the last row says little.

## Errors

- One chat answer out of 24 (the script ran three times) hit the 180 s limit on the answer stream (`model stream timed out`); it did not recur on the next run. The model is `qwen2.5:0.5b-instruct`; the cause was not examined.
- No ingestion errors and no page that failed to render or read.

## Not covered

A large book, a skewed or noisy scan, a page that mixes images and text, the `ollama` reader, and retry after a worker stops during the read stage.

## Rerun

The page set is in DVC ([experiments/pages/README.md](../../experiments/pages/README.md)). With Ollama running and both models pulled:

```sh
PAGE_READER=tesseract docker compose -p ocr341 up -d --build api worker
uv run python experiments/pages/scan_e2e.py --pages-dir data/pages --work <folder outside git>
docker compose -p ocr341 down
```
