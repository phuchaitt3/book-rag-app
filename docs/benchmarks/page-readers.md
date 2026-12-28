# Image-page readers on the #271 page set (#273): PROVISIONAL

Status: **partly checked.** The owner approved the page set's licence basis and checked 3 of the 50
pages against their images (b00p017, b01p040, b04p016; 2026-11-27, comment on #288); no correction
was needed. The spot-check stays at 3 pages (owner's decision, 2026-12-06, on #271). The other pages
are as proofread on Wikisource and cleaned by the script. Of the 40 questions the owner checked a
random 10 against the page text, not the image (`experiments/pages/README.md`; confirmed by the
owner in chat, 2026-12-06), and the other 30 are not checked. The owner's wording for the label
predates that check and stays as set on #271 (2026-11-19). Say so wherever a number from this page
set is cited: "provisional: ground truth spot-checked on 3 of 50 pages; questions not
owner-reviewed". The CER figures below do not use the questions.

## Choosing a reader

`PAGE_READER` selects what happens to image-only pages. The default is `tesseract`, and `none` skips
them (owner's decision, 2026-12-12, #356): Tesseract is in the worker image, needs no GPU and reads a
page faster than the vision models measured here; `qwen3.5:2b` has a lower CER and is slower.
Figures are from 10 dev pages, read as the page set's JPEGs, on one laptop (GTX 1660 Ti, 6 GB). They
are **provisional: ground truth spot-checked on 3 of 50 pages; questions not owner-reviewed.** CER is
the character error rate; lower is better.

| Setting | CER (case ignored) | Seconds per page, median / max | GPU memory | Against the [screen gate](#small-vlm-through-ollama-366-criteria-fixed-before-any-run) |
|---|---|---|---|---|
| `PAGE_READER=tesseract`, `vie+eng` (the default until #342) | 0.104 (0.102) | 3.8 median, see below | none | not a candidate; the baseline |
| `ollama`, `qwen3.5:0.8b` (default model) | 0.118 (0.073) | 15.2 / 20.9 | 2,036 MiB | **did not pass** (CER above 0.07) |
| `ollama`, `qwen3.5:2b` | 0.045 (0.043) | 31.5 / 41.4 | 3,410 MiB | **did not pass** (median over 30 s) |

- **Tesseract now reads with `vie` alone** (#342, 2026-12-22): on the 40 held-out pages its CER is
  0.098 against 0.113 with `vie+eng`, and its accent errors fall by 40%
  ([result](#result-342-2026-12-22-provisional)). `TESSERACT_LANGUAGES=vie+eng` restores the old
  setting. The dev row above is the old setting, measured on the laptop.
- **No vision model has passed.** `qwen2.5vl:3b` (4-bit) missed the CER target on the 40 held-out
  pages, 0.060 against at most 0.05, with one failed page counted as wrong
  ([result](#result-run-2026-12-24-and-2026-12-28-provisional); provisional: ground truth
  spot-checked on 3 of 50 pages; questions not owner-reviewed). The held-out pages were not run for
  the two vision models in the table. `qwen3.5:0.8b` is the
  default model to keep development fast, not a recommendation.
- **`qwen3.5:0.8b` errors:** it wrote one of the 10 pages entirely in capitals (CER 0.739) and often
  gets Vietnamese tone and vowel marks wrong. Its model card gives no Vietnamese score
  (findings/ocr-vietnamese-character-coverage, checked 2026-12-08).
- **Timing conditions differ.** The model times are in game mode (no CPU or GPU caps). Tesseract's
  3.8 s is a separate run on all 50 pages, on the CPU in night mode (turbo off), so do not compare
  the two directly (#367). In night mode `qwen3.5:0.8b` gave identical text with a median of 19.5 s,
  against 14.3 s in a game-mode run made for that comparison.
- **In the app** pages are rendered at 300 DPI, not read from these JPEGs. The one check of that path
  is 3 pages with `qwen3.5:0.8b` in night mode: CER 0.090, 0.093 and 0.146; 103.6, 23.7 and 26.6 s.
  It is not a benchmark.
- **Through Compose** (2026-12-08, night mode, pinned Ollama 0.40.17, `qwen3.5:0.8b`, fake
  embeddings): an image-only PDF of dev pages b00p061, b01p076 and b02p056 was uploaded to the API.
  All 3 pages were flagged and read, into 4 chunks with their page numbers; CER 0.083, 0.095 and
  0.146. The reader's requests took 170, 8.6 and 15.0 s. The first includes loading the model (about
  75 s by the server log) and used 170 of the 300 s timeout, so on a slower or busier machine the
  first page of a cold start may time out and be skipped until the book is processed again.
  Not tried: the reader and a real `bge-m3` on the same GPU.

To use a model: `ollama pull qwen3.5:0.8b` on the host, then set `PAGE_READER=ollama` (and
`PAGE_READER_MODEL` for another one). Full results:
["Dev screen result"](#dev-screen-result-2026-12-08-no-candidate-passed).

## Tesseract (vie+eng, 300 dpi setting, tessdata_fast 4.1.0), CPU only

Run on 2026-11-27: `experiments/pages/reader_cer.py` on the 50 pages (40 held-out, 10 dev), page
images as the set's JPEGs (a 1500 px width was requested; Wikimedia served 25 pages at
1920 px, 10 at 1280 px and 15 at 960 px, n = 50). Tesseract 5.4.0.20240606 on Windows, this laptop (GPU
capped at 1350 MHz, CPU turbo off; no GPU used). Raw rows:
`experiments/pages/results/tesseract-vie-eng-UNCHECKED.json`. CER is Levenshtein distance over
NFC-normalised, whitespace-collapsed text against the proofread Wikisource text.

| Measure | All pages (n = 50) | Held-out (n = 40) | Dev (n = 10) |
|---|---|---|---|
| Micro CER | 0.111 | 0.113 | 0.104 |

Mean per-page CER (n = 50) is 0.113 and the median time is 3.8 seconds per page (n = 50). By page:
3 below 0.05, 38 from 0.05 to 0.15, 9 from 0.15 to 0.30, none above 0.30. No intervals are computed.

Against the brief's target (CER at most 0.05 on the Vietnamese pages), Tesseract does not pass on
this set, provisionally.

### Correction to the first run

The first run (2026-11-19) reported micro CER 0.164 (n = 50). The OCR output of this run is
identical to it on all 50 pages; the difference is the ground truth. The page-set cleaner had
dropped headings and left markup in the text (#299), fixed in PR #315. Do not use 0.164.

## Limits

- The text has no running head or page number, so a reader that reads them is charged for them.
- Wikisource's proofread text drops the space the print puts before `;`, `:`, `?` and `!`. Ignoring
  that spacing in both texts gives micro CER 0.108 instead of 0.111 (n = 50). The metric above
  counts it.
- Footnote text is placed after the body, and the `(1)` markers on the page are not in the text.
- b02p096, the worst page (0.30), matches its scan; Tesseract read lines out of order. The other
  pages above 0.15 are not diagnosed.

## Layout model: PaddleOCR's stock recognisers cannot write Vietnamese (checked 2026-11-27)

A recogniser can only output characters in its dictionary. The `character_dict` in the shipped
`inference.yml` of `latin_PP-OCRv5_mobile_rec`, `PP-OCRv6_medium_rec` and `PP-OCRv6_small_rec`
(from `huggingface.co/PaddlePaddle`) was compared with the 54,649 non-space characters of the 50
page texts. Missing from the dictionary: 13.0%, 12.6% and 12.6% of those characters, mostly
vowels with two marks (ế, ờ, ấ, ạ, ớ, ả, ộ). PaddleOCR does accept `lang="vi"`
(`paddleocr/_utils/langs.py`), which selects such a model.

(standard: findings/ocr-vietnamese-character-coverage, checked 2026-11-27)

So these readers have a CER of at least about 0.126 on this set before any other error, above the
0.05 target and above Tesseract's 0.111. They are not run. Not covered: a PaddleOCR text detector
with a Vietnamese recogniser from elsewhere (for example VietOCR), or a fine-tuned model.

## Plan for the VLM reader (written before any VLM run; not run)

Model: Qwen2.5-VL-3B-Instruct, temperature 0, one fixed prompt asking for a transcription in
reading order with nothing added. Prompt and image size are chosen on the 10 dev pages only.

1. **Quality screen, Kaggle T4.** `transformers`, full precision (fp16), the 50 page images. The
   kernel downloads them from the image URLs in the manifest and checks each sha256, so no data is
   uploaded. It returns the raw text and seconds per page; scoring runs locally with
   `reader_cer.py`'s normalisation. Estimate 45 to 60 minutes (not measured): a daytime push asks
   first. A smoke run of one page comes first.
2. **Only if held-out micro CER is at most 0.05:** the same model as the app would serve it
   (Ollama `qwen2.5vl:3b`, 4-bit) on one machine, named in the result, under the GPU lock: CER on the 40 held-out pages,
   seconds per page, peak VRAM and RAM. If the full-precision screen fails, stop: the 4-bit model
   is not run.
3. **Hit@5 on the 40 questions**, local, for the ground-truth text (ceiling), Tesseract's text and
   the VLM's text, with the existing retrieval harness. Target: within 0.10 of the ceiling.
4. **Hallucination check:** the owner reads 10 VLM outputs against their images and counts
   invented lines; any invented line rejects it as the default for text pages.

Reporting: held-out micro CER with a 95% bootstrap interval resampling the 10 books (seed 273),
because pages of one book are not independent; the same interval for Tesseract; and the paired
difference. A diacritic-stripped CER is reported beside the full one, as the brief asks. The set
holds only Vietnamese prints of 1910 to 1925, not the brief's mix of layouts and languages.

### Settings of the screen (added 2026-11-28, before any VLM output existed)

- Model `Qwen/Qwen2.5-VL-3B-Instruct` at revision `66285546d2b821cf421d4f5eb2576359d3770cd3`,
  `transformers` 4.51.3, float16, greedy decoding, at most 3000 new tokens a page
  (`experiments/pages/kaggle_reader.py.tmpl`).
- Four configurations (`experiments/pages/reader_config.json`): an English or a Vietnamese prompt,
  and `max_pixels` of 1280 or 2560 patches of 28 x 28. All four run on the 10 dev pages only.
- Selection rule: the lowest dev micro CER; if others are within 0.002 of it, the smaller image
  size, then the English prompt. A page the model fails on counts as an empty transcription.
- Only the chosen configuration then runs on the 40 held-out pages, once. Scoring:
  `experiments/pages/vlm_score.py`.
- Kernel runs: `python scripts/kaggle_run.py build reader --prompts <manifest of one split>`, then
  `push reader` and `wait reader`.

The daytime-ask note in item 1 does not apply to a self-drive run (free quota).

## VLM screen: choice on the dev pages (2026-11-28, before any held-out run)

Kaggle T4, repository commit `3180e12`, no page failed or reached the token limit. Dev pages
(n = 10), micro CER; raw outputs in `experiments/pages/results/vlm-dev/`.

| Configuration | Micro CER (n = 10) | Without diacritics (n = 10) | Median seconds per page (n = 10) |
|---|---|---|---|
| en-1280 | 0.053 | 0.032 | 22.6 |
| en-2560 | 0.037 | 0.020 | 28.2 |
| vi-1280 | 0.164 | 0.144 | 21.0 |
| vi-2560 | 0.156 | 0.140 | 25.5 |

Tesseract on the same pages: 0.104 (n = 10). **Chosen by the rule above: en-2560** (no other
configuration is within 0.002). These dev figures chose the configuration, so they are not a
measure of its quality; the held-out pages are.

## VLM screen: held-out pages (2026-12-06, one run of the chosen configuration)

*Every figure in this section is provisional: ground truth spot-checked on 3 of 50 pages;
questions not owner-reviewed.*

Qwen2.5-VL-3B-Instruct, configuration en-2560, on the 40 held-out pages. Kaggle T4, started by hand
in the notebook editor (the manual route); repository commit `ea99a25`, settings as in "Settings of
the screen" above (revision `66285546...`, float16, greedy, at most 3000 new tokens). Raw outputs,
environment and scores: `experiments/pages/results/vlm-heldout/`. Scored with
`experiments/pages/vlm_score.py`, which reports Tesseract's text against the same reference.

| Held-out, n = 40 pages in 10 books | Micro CER | 95% interval (10 books, seed 273) |
|---|---|---|
| Qwen2.5-VL-3B, en-2560 | 0.044 | 0.036 to 0.053 |
| Tesseract (same pages) | 0.113 | 0.085 to 0.150 |
| Difference, VLM minus Tesseract | -0.069 | -0.103 to -0.044 |
| Qwen2.5-VL-3B without diacritics | 0.032 | not computed |

*(provisional: ground truth spot-checked on 3 of 50 pages; questions not owner-reviewed)*

- Mean per-page CER is 0.046 (provisional, as above). By page: 5 below 0.02, 22 from 0.02 to 0.05,
  11 from 0.05 to 0.10, 2 from 0.10 to 0.30, none above 0.30. The worst page is b03p050 (0.150;
  Tesseract 0.219). The VLM has the lower CER on 38 of the 40 pages (provisional).
- No page failed, none was empty and none reached the 3000-token limit (at most 725 new tokens).
  Median 23.9 seconds a page (dev screen: 28.2) and peak VRAM 8228 MiB on the T4 (provisional
  figures, one run).
- Which pages the VLM got wrong, and whether any wrong text is invented rather than misread, is not
  examined: that is the hallucination check, step 4 of the plan, not run.

Reading against the plan's gate (step 2: held-out micro CER at most 0.05), which is the brief's
reader target (CER at most 0.05 on the Vietnamese pages). That 0.05 is a target the brief fixed on
2026-11-15 "before any data" (`docs/design/brief-image-pages.md`, "Metrics and thresholds"); the
brief cites no source or measurement for the value, so it is a choice, not a finding. Against it,
the point estimate, 0.044, is below 0.05 but the interval's upper end, 0.053, is not (provisional).
On this evidence the screen does not rule the VLM out and does not settle that it meets the target.
Tesseract's whole interval, 0.085 to 0.150, is above 0.05 (provisional). The comparison with
Tesseract does not depend on the 0.05.

Limits of this result:

- It is the full-precision `transformers` model on a Kaggle T4, not the 4-bit Ollama model the app
  would serve. It says what the model can read, not what the app will do.
- Ten books is a small sample for the interval, and the set is Vietnamese prints of 1910 to 1925.
- The configuration was chosen on 10 dev pages and run once on the held-out pages; there was no
  second look at the held-out result to choose anything.
- The notebook's summary cell failed after the reader cell finished (a bug in the throwaway
  notebook, since fixed in the shared adapter). The two result files were downloaded by hand from
  the kernel's output panel, so there is no result zip.

## Retrieval on the 40 questions (#340): fixed before any result

Written and committed before the first retrieval run on this page set. A rule changed after a
result is seen is labelled so, and what it produces is exploratory.

- **Text sources:** the ground-truth text (`data/pages/text`, the ceiling) and Tesseract's text
  (the `hyp` rows of the committed results file above; no new OCR run). Both get the same NFC and
  whitespace normalisation as the CER run.
- **Index:** all 50 pages (40 held-out and 10 dev, the dev pages as distractors) as one corpus,
  chunked by `book_rag.chunking.chunk_book` at the app's defaults (1,200 characters, 150 overlap),
  each page on its own, so no chunk crosses a page.
- **Questions:** the 40 in `experiments/pages/questions.jsonl`, one per held-out page.
- **Harness:** [experiments/book-testset/bench.py](../../experiments/book-testset/bench.py), unchanged,
  run through [experiments/pages/hit_at_k.py](../../experiments/pages/hit_at_k.py): bge-m3 (fp32),
  BM25, reciprocal rank fusion (k = 60, 30 candidates per list), and bge-reranker-v2-m3 over the
  top 20.
- **Metric:** Hit@5 and Hit@1, where a hit is any chunk of the question's page in the top k.
- **Primary arm:** bge-m3 + BM25 fusion without the reranker, because the app's default is
  `RERANKER_PROVIDER=none`. The reranker, bge-m3 alone and BM25 alone are secondary and do not
  decide the verdict.
- **Intervals:** 95% percentile bootstrap, 10,000 resamples, seed 273. The headline resamples the
  10 books, as for CER; resampling the 40 questions is reported beside it. The difference
  Tesseract minus ground truth is paired by question.
- **Target rule** (from [the brief](../design/brief-image-pages.md#measurements)): on the primary arm,
  Hit@5 of Tesseract's text minus Hit@5 of the ground truth is at least -0.10 (point estimate) to
  pass. If it passes but the book-resampled interval reaches below -0.10, the result says so.
  Hit@1 has no target.

### Result (run 2026-12-01): PROVISIONAL

**Tesseract's text passes the target on the primary arm, but not clearly:** Hit@5 falls from
100.0% to 95.0% (n = 40 questions), a difference of -5.0 points against a margin of 10, and the
book-resampled interval reaches -12.5.

Hit rate in percent, 95% interval resampling the 10 books in brackets; n = 40 questions; difference
is Tesseract minus ground truth, in points.

| Arm | Metric | Ground truth | Tesseract | Difference |
|---|---|---|---|---|
| bge-m3 + BM25 fusion (primary) | Hit@5 | 100.0 | 95.0 (87.5 to 100.0) | -5.0 (-12.5 to 0.0) |
| bge-m3 + BM25 fusion (primary) | Hit@1 | 100.0 | 90.0 (82.5 to 97.5) | -10.0 (-17.5 to -2.5) |
| fusion + reranker | Hit@5 | 100.0 | 97.5 (92.5 to 100.0) | -2.5 (-7.5 to 0.0) |
| fusion + reranker | Hit@1 | 100.0 | 97.5 (92.5 to 100.0) | -2.5 (-7.5 to 0.0) |
| bge-m3 only | Hit@5 | 100.0 | 90.0 (82.5 to 97.5) | -10.0 (-17.5 to -2.5) |
| bge-m3 only | Hit@1 | 100.0 | 87.5 (80.0 to 95.0) | -12.5 (-20.0 to -5.0) |
| BM25 only | Hit@5 | 100.0 | 95.0 (87.5 to 100.0) | -5.0 (-12.5 to 0.0) |
| BM25 only | Hit@1 | 100.0 | 85.0 (75.0 to 95.0) | -15.0 (-25.0 to -5.0) |

Every ground-truth figure is 100.0 (n = 40), so its interval has no width. Resampling questions
instead of books gives -12.5 to 0.0 for the primary Hit@5 difference and -20.0 to -2.5 for Hit@1.

On the primary arm, Hit@5 misses 2 of the 40 questions with Tesseract's text (pages b02p043, page
CER 0.274, and b07p134, 0.149), and Hit@1 misses 4 (those two, b00p017, 0.165, and b04p032, 0.096).
The causes are not diagnosed.

**How much this can show: little beyond "no large loss".** The ceiling is saturated: the index is
only 80 chunks (ground truth; 83 with Tesseract's text), and each question was written by reading
its page. A search in a whole book has many more similar pages to confuse, and neither the size of
the OCR loss there nor on questions written without the page is measured.

**Setup.** Code and rules: commit `fafcd36`, made before the run. Laptop, GTX 1660 Ti (6 GB), GPU
clock capped at 1350 MHz, CPU turbo off; fp32, torch 2.11.0+cu128, Python 3.12. Raw ranks per
question and arm:
[hit-at-k-PROVISIONAL.json](../../experiments/pages/results/hit-at-k-PROVISIONAL.json).

How this differs from the app: the harness's BM25 uses single words, while the app's stored BM25
also uses word pairs; the app searches within a chosen book, and its chunks can cross pages.

Rerun (after `dvc pull data/pages.dvc`; `<work>` is a folder outside the repository), once per text
source, then score:

```sh
uv run --with sentence-transformers --with scipy --with torch   --index https://download.pytorch.org/whl/cu128   python experiments/pages/hit_at_k.py run truth data/pages <work>     # then: run tesseract
uv run python experiments/pages/hit_at_k.py score <work> experiments/pages/results/hit-at-k-PROVISIONAL.json
```

## Ollama 4-bit run of the screened model: setting fixed before the run (#273)

Written and committed on 2026-12-24, before any run of this model for plan step 2. No rule here
changes after a held-out result is seen.

- **Model:** Ollama `qwen2.5vl:3b` (digest `fb90415cde1e`, Q4_K_M), in the pinned image of
  [README.md](README.md), "Local Ollama", under the GPU lock, on one machine named in the result.
- **Prompt:** the English prompt of the chosen screen configuration
  (`experiments/pages/reader_config.json`, en-2560).
- **Settings:** temperature 0, at most 3000 output tokens, context 8192, one request at a time.
- **Image size:** Ollama has no `max_pixels` setting, so `ollama_run.py --max-pixels 2007040`
  shrinks a larger page before sending it (bicubic, sides multiples of 28, PNG), to the screen's
  limit. This is not the screen's exact preprocessing (another resize code, and Ollama applies its
  own limit afterwards). Each row's `prompt_tokens` shows what the model was given; if Ollama shrinks
  further, the result says so.
- **Failed pages:** a page that fails or reaches the token limit is kept as it is (a failed page is
  an empty transcription) and is not rerun with other settings.
- **Targets, from the plan:** held-out micro CER at most 0.05, and Hit@5 on the 40 questions within
  0.10 of the ground truth's on the primary arm.

### Result (run 2026-12-24 and 2026-12-28): PROVISIONAL

*Every CER and Hit@5 figure in this section is provisional: ground truth spot-checked on 3 of 50
pages; questions not owner-reviewed.*

**The 4-bit model misses the CER target and passes the Hit@5 target.** One of the 40 held-out pages,
b08p041, failed (the server answered HTTP 500, "unexpected EOF"). By the rule above it counts as an
empty transcription and was not rerun.

| Measure | Target | 4-bit result | Against the target |
|---|---|---|---|
| Held-out micro CER, n = 40 pages in 10 books | at most 0.05 | 0.060 (95% interval 0.040 to 0.095) | **fail** |
| Hit@5, primary arm, n = 40 questions | ground truth minus 0.10 at least | 97.5% against 100.0% | pass |
| Seconds per page, median (range), 39 pages | none set | 51.9 (30.9 to 148.6) | |
| Peak VRAM, whole card | none set | 4,370 MiB | |
| Peak RAM of the Ollama container | none set | 3,309 MiB | |

- **The failed page decides the CER verdict.** On the 39 pages it read, the CER is 0.046 (the
  full-precision model on the same 39: 0.044). This was computed after seeing the result, so it is
  exploratory and does not change the verdict. The cause of the failure is not known: the container
  was removed before its log was read. Docker had 3.8 GiB of memory, which may matter (not tested).
- CER with diacritics stripped: 0.047. Tesseract (`vie+eng`) on the same 40 pages: 0.113 (0.085 to
  0.150). 4-bit minus Tesseract: -0.053 (-0.090 to -0.009). The model has the lower CER on 37 of 40
  pages.
- 4-bit minus full precision (Kaggle): +0.015 (-0.002 to 0.048), paired by page, books resampled.
- By page, on the 39 read: 6 below 0.02, 19 from 0.02 to 0.05, 12 from 0.05 to 0.10, 2 from 0.10 to
  0.30. No page reached the 3000-token limit (at most 725 output tokens).
- Hit@5 and Hit@1 are both 97.5% (book-resampled interval 92.5 to 100.0) on the primary arm and with
  the reranker. The only question missed on those two arms is b08p041's, because the page has no
  text. bge-m3 alone and BM25 alone: Hit@5 97.5%, Hit@1 92.5%. The ceiling is saturated (80 chunks),
  so this shows little beyond "no large loss", as for Tesseract (95.0%).
- The brief sets no time or memory budget yet. The model sat wholly on the card (2,781 MiB).

**Setup.** Laptop, i7-9750H, GTX 1660 Ti (6,144 MiB), 15.9 GiB of memory, Docker 3.8 GiB; CPU at most
99% (turbo off), GPU clock capped at 1350 MHz, Lenovo mode quiet; Ollama 0.40.17, digest
`fb90415cde1e`. 10 pages were read on 2026-12-24 and the other 40 (30 held-out, 10 dev) on
2026-12-28, with the same settings. Prompt tokens were at most 2,584, about the image limit plus the
prompt. The dev pages were read only to build the search index. Raw output, scores and ranks:
`experiments/pages/results/ollama-4bit-heldout/`. The search run uses `hit_at_k.py`, changed so that
a page with no text has no chunk and its question cannot hit.

## Not done

Tracked in #273:

- The hallucination check (plan step 4): the owner reads 10 VLM outputs against their images and
  counts invented lines.
- The choice of the default reader and its record.
- The cause of the b08p041 failure, and whether it repeats.

## Small VLM through Ollama (#366): criteria fixed before any run

Written 2026-12-07, before any of these models was pulled or run. A rule changed after a result is
seen is labelled so, and what it produces is exploratory. Every figure keeps the page set's
"provisional" label.

**Changed 2026-12-08, after the dev results were seen (owner's decision).** The rule that a reader
which had not passed by 2026-12-14 is rejected and its code removed is withdrawn. Readers stay in
the code as options, each listed with its measured performance, so that the person running the app
chooses. Keeping a reader this way does not mean it passed: the pass criteria below are unchanged.

**Candidates:** Ollama `glm-ocr`, `qwen3.5:0.8b`, `qwen3.5:2b`. Runtime: the pinned Ollama image of
[README.md](README.md), "Local Ollama", on this laptop (GTX 1660 Ti, 6 GB), under the GPU lock.

**Fixed settings:** temperature 0, at most 3000 output tokens, context 8192, thinking off where a
model has it, one request at a time, the set's JPEGs unchanged.

**Chosen on the 10 dev pages only:** the prompt, between two per model: (a) the English prompt of
the Qwen2.5-VL screen (`experiments/pages/reader_config.json`), (b) `Text Recognition:` for
`glm-ocr`, or the Vietnamese prompt of that screen for the Qwen models. A further setting added
after seeing dev results is allowed, on dev pages only, and is listed with its reason.

**Measured:**

- *CER:* micro CER with the normalisation of `reader_cer.py`. A failed page counts as an empty
  transcription. A page that reaches the token limit counts as failed for the page count below.
- *Seconds per page:* wall time of the request, model already loaded; median and maximum. The
  first (loading) request is reported apart.
- *VRAM:* peak `nvidia-smi` memory used on the card, and whether `ollama ps` shows the model fully
  on the GPU.
- *RAM:* peak memory of the Ollama container (`docker stats`).
- *Invented line:* a line or sentence of the output that has no counterpart on the page image
  (added or repeated text). A misread of text that is on the page is not one.

**Screen gate (dev, n = 10).** A model goes forward only if all hold: micro CER at most 0.07;
median at most 30 s per page and no page over 120 s; fully on the GPU with peak card memory at most
5,632 MiB; container RAM at most 4 GiB; no failed page. The winner is the lowest micro CER among
those; within 0.002 of each other, the faster one. If none passes, stop: no held-out run.

**Pass, as an option beside Tesseract (held-out, n = 40, winner only, one run).** All must hold:

1. Micro CER at most 0.05 (the brief's target). If the book-resampled 95% interval reaches above
   0.05, the result says so.
2. The paired difference from Tesseract (held-out 0.113) has a book-resampled 95% interval wholly
   below 0.
3. The speed and memory limits of the screen gate.
4. At most 1 failed page of 40.
5. Invented text, by the check below on all 40 pages. Confirmed on 2 or more pages: rejected. On
   exactly 1 page it can ship only as an opt-in with that warning written down.

**Invented-text check** (changed 2026-12-07, before any model run: the owner replaced reading 10
whole outputs with reading only what code flags). Output and ground truth are compared word by
word, ignoring case, punctuation and tone and vowel marks. Code flags (a) 5 or more consecutive
output words with no match in the ground truth and (b) a 5-word phrase that occurs more often in
the output than in the ground truth. The owner reads each flagged span beside the page image and
says whether it is invented. Before any candidate runs, the script is tried on the committed
Tesseract output (how often it flags without invention) and on lines planted into the ground truth
(how many it finds); the length of 5 may be changed on that evidence only, and both rates are
reported. No agreed metric for this was found: the check is this project's own design
(departs from standard: findings/vlm-ocr-invented-text-metrics, checked 2026-12-07, finds none).
It cannot tell a single swapped word or name from a misread; CER counts those.

**Default.** `PAGE_READER` keeps its default (`none`) and Tesseract stays. The new reader is
described as the better choice for text pages only if it passes with **no** confirmed invented text
on the 40 pages (the brief's rule) and its Hit@5 on the 40 questions is not below Tesseract's.

**What this cannot show:** the app renders pages at 300 DPI, while these runs use the set's JPEGs
(960 to 1920 px wide); ten books of 1910 to 1925 prints; invented text shorter than the flagged
length is not seen.

### Invented-text check, tried before any candidate ran (2026-12-07)

`experiments/pages/invented_text.py`, tested on the committed Tesseract output and on planted lines.
No model of this screen had been pulled or run.

**Rule (b), reading used.** "Occurs more often in the output than in the ground truth", taken
literally, includes a phrase that occurs once in the output and never in the ground truth, so one
misread word flags it: on the Tesseract output that flags all 40 held-out pages and 5,519 of 12,211
words at length 5. The script reads (b) as repeated text: the phrase occurs **at least twice** in
the output and more often than in the ground truth.

**Flags on Tesseract's held-out output** (n = 40 pages, 12,211 output words). Read from the text
alone, not against the images, the spans at length 5 are running heads with page numbers, which the
ground truth leaves out, and garbled characters; none looks invented.

| Length | Pages flagged | Spans | Words flagged |
|---|---|---|---|
| 3 | 33 | 69 | 362 |
| 4 | 24 | 42 | 281 |
| **5** | **14** | **18** | **185** |
| 6 | 9 | 11 | 150 |
| 8 | 4 | 5 | 112 |

**Planted lines found** at length 5 (one line per page, n = 50 pages; found = at least half of its
words flagged; "added" is text from another book, "repeated" is text of the same page again):

| Planted into | Kind | 3 words | 4 words | 5 words | 6 words | 8 words | 12 words |
|---|---|---|---|---|---|---|---|
| Ground truth | added | 0 | 0 | 50 | 50 | 50 | 50 |
| Ground truth | repeated | 0 | 1 | 50 | 49 | 50 | 49 |
| Tesseract output | added | 1 | 7 | 50 | 49 | 50 | 50 |
| Tesseract output | repeated | 4 | 6 | 48 | 47 | 47 | 47 |

**The length stays 5, and it is this project's own choice, not a standard** (departs from standard:
no shared definition or length found, findings/vlm-ocr-invented-text-metrics, checked 2026-12-07).
It trades reading time against the shortest line seen: length 4 would add 10 held-out pages to read
on this output; length 6 misses 5-word lines. Invented text of 4 words or fewer is mostly not seen. Planting into the ground truth
is nearly certain to succeed by construction, so the Tesseract rows are the harder test; both use
real Vietnamese from these books, not text a model made up.

**Rule (a) does nearly all the work.** Each ground-truth word can be matched once, so an extra copy
is already unmatched. With (b) removed, the Tesseract flags are the same (14 pages, 185 words) and,
of the planted repeats of 5, 6, 8 and 12 words (400 plants), one fewer is found. Both rules stay.

**Also reported, gating nothing** (added 2026-12-07, before any model run), for Tesseract and each
candidate, with words folded as above. *Word insertion rate:* words inserted in a minimal word-level
edit of the ground truth into the output, over ground-truth words. *Repeated 5-grams:* occurrences
of a 5-word phrase after its first one, summed over pages; the ground truth's own count is given
beside it, because these pages repeat phrases themselves. Distil-Whisper reports both ideas for
speech (findings/vlm-ocr-invented-text-metrics); the counting here is this project's.

| Tesseract | Word insertion rate | Repeated 5-grams (ground truth) |
|---|---|---|
| held-out (n = 40) | 0.022 | 57 (140) |
| dev (n = 10) | 0.017 | 28 (42) |

```
python experiments/pages/invented_text.py flag data/pages experiments/pages/results/tesseract-vie-eng-UNCHECKED.json <out.json>
python experiments/pages/invented_text.py plant data/pages
python experiments/pages/invented_text.py plant data/pages --base experiments/pages/results/tesseract-vie-eng-UNCHECKED.json
```

### Dev screen result (2026-12-08): no candidate passed

Laptop (GTX 1660 Ti), pinned Ollama 0.40.17, **game mode** (CPU turbo on, GPU uncapped), 10 dev
pages, one run per model and prompt, model unloaded between prompts. Page set still provisional.
Tesseract on the same pages: micro CER 0.104.

| Model, prompt | Micro CER (gate 0.07) | Median s (gate 30) | Max s (gate 120) | Card MiB | Container MiB |
|---|---|---|---|---|---|
| `qwen3.5:2b`, en | 0.044 | **31.2** | 42.0 | 3,410 | 2,895 |
| `qwen3.5:2b`, alt | 0.045 | **31.5** | 41.4 | 3,410 | 2,972 |
| `qwen3.5:0.8b`, alt | **0.118** | 15.2 | 20.9 | 2,036 | 3,017 |
| `qwen3.5:0.8b`, en | **0.121** | 16.7 | 56.3 | 2,036 | 2,958 |
| `glm-ocr`, alt | **0.169** | **45.6** | 55.6 | 3,814 | 3,196 |
| `glm-ocr`, en | **0.170** | **51.3** | 83.2 | 3,814 | 3,201 |

Bold figures fail the gate. No failed or token-limit pages; every model fully on the GPU. Docker's
VM is capped at 4 GB here, so the 4 GiB RAM limit could not have been exceeded. By the criteria
above no model goes forward. Whether to try one more dev setting (`qwen3.5:2b-q4_K_M`, to gain
speed) or reject was still open when this was written. The 40 held-out pages have not been run.

CPU peak 100 °C (average 91 to 93 °C), GPU peak 74 °C. First request to the last: 31 min 42 s.

A 2-page timing check in night mode came first (not part of the screen): `qwen3.5:2b` took 26.7 and
32.1 s a page, and 107 s for the first page after Docker started. Game mode was then chosen by the
owner.

**Seen after the results, exploratory, gating nothing.** `qwen3.5:0.8b` wrote page `b01p076`
entirely in capitals (CER 0.739). With letter case ignored on all 10 pages:

| Reader | Micro CER, case ignored |
|---|---|
| `qwen3.5:2b`, en / alt | 0.043 / 0.043 |
| `qwen3.5:0.8b`, alt / en | 0.073 / 0.074 |
| `glm-ocr`, alt / en | 0.167 / 0.169 |
| Tesseract | 0.102 |

`glm-ocr`'s CER with tone and vowel marks stripped is 0.036, so its errors are mostly marks.

**Scorer fix:** `vlm_score.py` reported the upper of the two middle values as the median for an even
number of pages. The medians above are true medians. Medians it printed before this fix (#273) may
be slightly high.

### The same screen on a Kaggle T4 (exploratory, 2026-12-08)

`kaggle_small_vlm.py.tmpl`: the same prompts and pages through `transformers` 5.27.0 in float16.
Another runtime and weight precision than the app's, so it gates nothing.

| Model | Micro CER en / alt | Median s en / alt | 20 pages, Kaggle | 20 pages, laptop |
|---|---|---|---|---|
| `glm-ocr` | 0.169 / 0.170 | 34.8 / 32.7 | 650 s | 850 s |
| `qwen3.5:0.8b` | 0.121 / 0.119 | 26.5 / 27.5 | 539 s | 330 s |
| `qwen3.5:2b` | 0.045 / 0.043 | 30.9 / 30.1 | 599 s | 574 s |

CER agreed with the laptop to about 0.002 in every row. The whole notebook took 1,904 s, of which
about 2 minutes was images, install, download and load: no faster than the laptop, and it needed
manual clicks.


## Accent errors of Tesseract (#342): fixed before any run

Written and committed 2026-12-22, before any configuration below was run. A rule changed after a
result is seen is labelled so, and what it produces is exploratory. Every figure is provisional:
ground truth spot-checked on 3 of 50 pages.

**Why now.** Tesseract is the default reader, and its errors cost some retrieval (#340). About 40%
of its character errors seem to be Vietnamese marks only.

**Measures,** from the texts normalised as for the CER above:

- *Accent error rate* (the one to reduce): (edit distance of the texts minus edit distance after
  removing every Vietnamese mark from both, `đ` counting as `d`) / characters in the reference. It
  is the part of the CER that disappears when marks are ignored.
- *Words wrong in their marks only:* reference words aligned with a word that has the same letters
  and different marks, as a share of reference words. This is what keyword search feels.
- CER, and seconds per page.

**Engine:** the one the app ships, Tesseract 5.5.0 from Debian in a container, on the PC, reading the
set's JPEGs. The baseline is `vie+eng` with `tessdata_fast` 4.1.0, no image step.

**Step 1, model:** `tessdata_fast` or `tessdata_best` (4.1.0), each with `vie+eng` and with `vie`
alone. The language arm is added to the issue's list because the output holds letters Vietnamese
does not use (`ö`, `ü`), which can only come from the English model.

**Step 2, image,** on the step 1 choice: first width, enlarging pages narrower than 1920, 2560 or
3200 px to that width (Lanczos, never shrinking); then, at the chosen width, one clean-up at a time:
contrast stretch, background flattening, 3 px median filter, sharpening, and Tesseract's own adaptive
Otsu and Sauvola binarisation.

**Choice, on the 10 dev pages only:** at each step the lowest accent error rate among configurations
whose CER is not above the baseline's. A step must lower it by at least 0.001 to be kept; otherwise
the simpler setting stays.

**Step 3, dictionary correction,** only if steps 1 and 2 leave the dev accent error rate above half
the baseline's. It also reports invented words: words the pass changed into something that is not the
word on the page.

**Held-out:** one run of the chosen configuration and of the baseline on the 40 held-out pages. The
default changes only if all hold:

1. the accent error rate falls by at least 20% of the baseline's, and the 95% interval of the paired
   difference (resampling the 10 books, seed 273) is below zero;
2. the CER is not higher;
3. the median time per page is at most 3 times the baseline's in the same container.

A choice that drops `eng` also needs a check that English text is not read worse, because the setting
applies to every scanned page. The 20% and the factor 3 are judgement, not findings.

**Changed 2026-12-22, after dev results were seen, before any held-out run.** The script turned a page
grey before enlarging or cleaning it. Tesseract then returned no text for dev pages b07p042 and
b08p081 at 2560 px and wider, with contrast stretch and with the median filter: they are brown paper
on a white scanner bed, and one threshold on the grey image separates the paper from the bed, not the
ink from the paper. In colour Tesseract reads both. The image steps now keep the colour and were run
again; the grey runs are in `experiments/pages/results/accents/dev-grey/` and choose nothing.

**Time limit applied on the dev pages (2026-12-22, before any held-out run).** A configuration that
cannot meet held-out condition 3 is not a candidate. This removes background flattening: it had the
lowest accent error rate in colour, but takes 5 to 18 s a page by itself, against 2.3 s for the whole
baseline, and it would need an image library in the app.

**Step 3 rules (2026-12-22, before the pass was run).** Steps 1 and 2 leave the dev accent error rate
at 0.029, above half the baseline's (0.024), so the pass is tried on the chosen configuration's text.
The word list is the Vietnamese spelling dictionary of Debian's `hunspell-vi` 1:25.2.3-1 (6,631
entries). A word that is not in the list, but has the letters of a listed one once marks are ignored,
is replaced:

- *unique:* only when exactly one listed word has those letters;
- *frequent:* by the most frequent of them (`wordfreq` 3, Vietnamese list).

A word already in the list is never touched, so an error that makes another real word (`cỏ` for `cô`)
stays. The pass is kept only if it lowers the dev accent error rate by at least 0.001, the CER is not
higher, and it repairs more words than it invents. *Invented* counts every replacement that is not
the word on the page, whether the word was right before or wrong.

**English check, fixed 2026-12-22 before it was run.** The choice on the dev pages is `tessdata_fast`
with `vie` alone, which drops `eng`. Ten pages of English prose (*On the Origin of Species*, Project
Gutenberg 2009) are drawn at 300 dpi, once clean and once degraded like a poor scan (tinted paper,
slight turn, blur, noise, 1280 px wide, strong JPEG compression). Pass: on each of the two sets the
CER with `vie` is at most 0.01 above the CER with `vie+eng`. The 0.01 is judgement. If it fails, the
default keeps both languages, whatever the held-out pages say.

### Result (#342, 2026-12-22): PROVISIONAL

*Every figure is provisional: ground truth spot-checked on 3 of 50 pages.*

**The default changes to `vie` alone.** On the held-out pages accent errors fall by 40%, the CER is
lower and reading is not slower. No other option was worth keeping.

**The figure for the texts committed for #273** (Tesseract 5.4.0 on the laptop, `vie+eng`, n = 50): CER
0.111, of which 0.044 is accents only; 16.6% of the words are wrong in their marks only
(`results/accents/committed-baseline.json`).

**Dev pages, n = 10.** Tesseract 5.5.0 in the container; lower is better. Seconds are the median with 4
pages read at once, one thread each, so compare them only with each other.

| Step | Configuration | CER | Accent error rate | Words wrong in marks only | Seconds |
|---|---|---|---|---|---|
| baseline | fast, `vie+eng` | 0.106 | 0.048 | 18.0% | 2.8 |
| 1 | best, `vie+eng` | 0.098 | 0.042 | 15.7% | 8.4 |
| 1 | **fast, `vie`** (chosen) | 0.086 | 0.029 | 11.4% | 1.6 |
| 1 | best, `vie` | 0.086 | 0.030 | 11.7% | 4.4 |
| 2 | at least 1920 px wide | 0.092 | 0.030 | 11.6% | 2.6 |
| 2 | at least 2560 px wide | 0.113 | 0.030 | 11.6% | 3.7 |
| 2 | at least 3200 px wide | 0.133 | 0.031 | 11.8% | 5.7 |
| 2 | contrast stretch | 0.090 | 0.029 | 11.2% | 2.2 |
| 2 | background flattening | 0.099 | 0.028 | 10.6% | 17.1 |
| 2 | median filter | 0.100 | 0.030 | 11.8% | 3.1 |
| 2 | sharpening | 0.128 | 0.035 | 12.9% | 2.3 |
| 2 | adaptive Otsu | 0.639 | 0.033 | 8.8% | 3.1 |
| 2 | Sauvola | 0.278 | 0.024 | 9.2% | 1.4 |

*(steps 2 and 3 use fast, `vie`)*

- `tessdata_best` helps only while `eng` is loaded; with `vie` alone it gains nothing and is slower.
- Adaptive Otsu and Sauvola look good on accents because they lose text: a missing word has no wrong
  accent. Their CER rules them out.
- One page at a time, the baseline takes 2.3 s and the choice 2.2 s.

**Dictionary pass, dev pages:** not kept. It cannot see most of the errors: 282 of the 365 words wrong in
their marks only are themselves listed words.

| Variant | Words changed | Repaired | Invented (of which were right before) | Accent error rate |
|---|---|---|---|---|
| no pass | | | | 0.0293 |
| unique | 5 | 1 | 4 (1) | 0.0294 |
| frequent | 137 | 49 | 88 (28) | 0.0299 |

**English check:** passed. CER goes from 0.0002 to 0.0050 on the clean pages and from 0.0002 to 0.0026
on the degraded ones (n = 10 each), inside the 0.01 limit. English is read slightly worse.

**Held-out pages, n = 40 in 10 books,** one run; 95% intervals resample the books (seed 273).

| Measure | `vie+eng` | `vie` | Difference |
|---|---|---|---|
| Accent error rate | 0.043 (0.035 to 0.051) | 0.026 (0.020 to 0.032) | -0.017 (-0.020 to -0.014) |
| CER | 0.113 (0.085 to 0.150) | 0.098 (0.069 to 0.135) | -0.015 (-0.018 to -0.012) |
| Words wrong in marks only | 16.4% (13.9 to 18.7) | 10.1% (8.0 to 12.2) | -6.3 (-7.6 to -5.0) |
| All wrong words | 25.3% (20.8 to 30.1) | 18.2% (13.9 to 22.9) | -7.1 (-8.0 to -6.1) |
| Median seconds, 4 pages at once | 3.7 | 2.1 | |

Conditions: accent errors fall by 39.7% (at least 20% needed) with the interval below zero; the CER
is lower; the time is lower. Accent errors fall on all 40 pages; the CER rises on 1.

**What this does not show**

- One word in ten still has a wrong accent, and the CER of 0.098 stays above the brief's 0.05. The
  vision model of #273 had 0.044 on the same pages.
- Retrieval was not run again, so the effect on the right page being found is not known.
- The pages are Vietnamese prints of 1910 to 1925. Modern Vietnamese, and Vietnamese pages with
  English passages, are not measured; the English pages are drawn, not scanned.
- Images were the set's JPEGs, not pages rendered by the app at 300 dpi.
- The first choice of clean-up on the dev pages would have been background flattening; the time limit
  removed it. A faster version might gain a little.

Rerun: the commands are at the top of the scripts in `experiments/pages/ocr_accents/`; raw texts and
scores are in `experiments/pages/results/accents/`.
