# Image-page readers: history (#273, #340, #342, #366)

Plans and checks made before the runs, moved here word for word. The current results are in [page-readers.md](page-readers.md). PROVISIONAL, as there: ground truth spot-checked on 3 of 50 pages; questions not owner-reviewed.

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

## Invented-text check, tried before any candidate ran (2026-12-07)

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
