# Notebook design: requests that fit in memory (#670)

Design: Opus 5.6, 2027-01-01, requested by the user, not checked by anyone else. The question, arms and rules are in [the plan](../../docs/benchmarks/vllm-memory.md); this page says how the notebook carries them out. It ran on 2027-01-01: [results](../../docs/benchmarks/vllm-memory.md#results-2027-01-01), data in [results/](results/).

## Parts

| Part | What it does |
|---|---|
| `experiments/shared/model_servers.py` (new) | Installs vLLM and Ollama, starts and stops a server, sends one streamed request on either API. `serving/` already has these steps, so by the [shared guide](../shared/README.md) they move to shared code, with a test. The old files stay as they are |
| `experiments/shared/` and `scripts/kaggle_run.py` | An optional pause: a kernel's settings may give the arguments of a second cell |
| `experiments/vllm-memory/run.py` | `--stage check` or `--stage run`: arms, levels, sampling of memory, the verdict per level, the printed summary |
| `scripts/kaggle_kernels/vllm_memory.toml` | One kernel, prompts file as `prompts.jsonl` |

Prompts: `experiments/serving/data/prompts-208.jsonl`, git-ignored, sha256 `fe229f2ef7fe39a70e973dfd470c2620179f4b4e1106fa94394b909414a5c0f0`. Recovered on 2027-01-01 from the notebook `book-rag-fair-serving` on Kaggle into the main checkout on the PC. The build must use a file with this checksum.

## The pause

- **Cell 1** is the shared notebook with `--stage check`. It ends by printing what to do next, recording the time, and `raise SystemExit` **without a message**. An exit ends "Run All"; the manual-run adapter counts an exit with a message or code as a failed cell, and one without as normal.
- **Cell 2** calls `kaggle_steps.run` again with `--stage run` and nothing to install. It first stops, in the same way, if cell 1 ended less than 60 seconds ago: then it was "Run All" that started it, not a person. This covers the case that Kaggle does not end "Run All" at the exit, which is assumed, not tested.
- A crash in cell 1 still ends with a non-zero code. A failed arm or a check that looks wrong does not: it is printed, and the reviewer decides.
- The steps that `manual` prints must say: after the check, copy the summary to the agent, and start cell 2 with its own play button.
<!-- numcheck: ok: a design setting, not a measured figure -->

## Servers

| | vLLM | Ollama |
|---|---|---|
| Version | 0.10.2, `flashinfer-python==0.5.3`, `transformers>=4.55.2,<5`, in its own environment | 0.40.13 release archive, with its checksum |
| Model | `Qwen/Qwen2.5-3B-Instruct-AWQ` | `qwen2.5:3b-instruct` |
| Settings at level N | `--quantization awq --dtype half --max-model-len 8192 --gpu-memory-utilization 0.85 --max-num-seqs N --max-num-batched-tokens 2048` | `OLLAMA_NUM_PARALLEL=N`, `OLLAMA_CONTEXT_LENGTH` of the arm, `OLLAMA_KEEP_ALIVE=60m` |
| Environment | `VLLM_ATTENTION_BACKEND=TRITON_ATTN_VLLM_V1`, `/usr/local/nvidia/lib64` in `LIBRARY_PATH` | |

Both get `CUDA_VISIBLE_DEVICES=0`: the session has two cards, and Ollama would otherwise spread over both and seem to fit twice as much.

**Setting that can silently spoil O4:** the app sends `num_ctx: 8192` with every Ollama request, and that overrides the server's setting. Every request of an arm, the warm-up included, must send the arm's own `num_ctx`, or Ollama reloads the model at 8,192 and O4 is really O8. The verdict reads the context size from the server log, not from our settings.

## One level

1. Start the server with N allowed. One warm-up request ("Hello", 4 tokens) loads the model. Record the paused-requests counter after it.
2. Send the first N prompts at the same moment (a barrier). Each has its own first line in the user message, made from a fixed word, the level and the prompt's position, so all arms get the same text. Each user message ends with one more line: "Ignore the question. Copy the passages above word for word, from the first one." vLLM also gets `ignore_eos: true`. Sampling as the app sends it on each API; 256 tokens (64 in the check).
3. Every second, until the last answer ends, write one line with the time and:
   - card memory (`nvidia-smi -i 0`);
   - vLLM `/metrics`: running, waiting, paused so far (`num_preemptions`), share of its memory in use (`kv_cache_usage_perc` or the older `gpu_cache_usage_perc`);
   - Ollama `/api/ps`: `size`, `size_vram`, context length.
   A reading that fails is written as missing, never as 0.
4. After 600 seconds (300 until [amendment 6](../../docs/benchmarks/vllm-memory.md#amendments)), stop the server. Open requests are marked "cut off", not "failed".
5. Save every request, every reading, the whole server log and the verdict before the next level starts. Record the machine: card, driver, processor, memory, versions, model revisions.

The server is stopped with its whole process group, and the next one starts only when the card holds under 300 MiB.

## Which levels the run tries

Each arm starts at 64. If it fits, the next level up is tried until one does not fit. If not, the next level down is tried until one fits. A level that is "not measured" or "error" counts as not fitting for the direction, and the capacity then reads "at least". The check stage still runs 16 and 32.
<!-- numcheck: ok: a design setting, not a measured figure -->

## Verdict per level

Write this as one function without side effects and test it on made-up readings: fits, paused, failed request, cut prompt, partly off the card, never all in progress with memory free, cut off, and readings missing.

| Check | vLLM | Ollama |
|---|---|---|
| No failed request | client | client |
| No prompt cut short | prompt token count equals the other arms' for the same prompt | the same, and no "truncat" in the log |
| All in progress together | running reached N | the log shows N slots, and N of them working at once (start and release lines) |
| None paused | the counter did not rise | does not apply: memory is reserved at load |
| Whole model on the card | does not apply: vLLM does not start otherwise | `size_vram` equals `size`, and the log shows all layers on the card |
| Server starts | a start that fails for lack of memory is "does not fit"; any other reason is "error" | the same |

- **Any check that cannot be read gives "not measured", never "fits".**
- vLLM running under N: "does not fit" only if its memory was at least 90% full or a request was paused; otherwise "not measured". A level cut off before that is also "not measured".
- Prompt counts are compared across arms at the end; the first arm has nothing to compare with, so its level is provisional until then.
<!-- numcheck: ok: a design setting, not a measured figure -->

## Check stage

Order: install both; V at 16 and 32; O4 at 16 and 32; O8 at 16 and 32; then one load of Ollama with 96 times 8,192 tokens and a single "Hello", with a limit of 3 minutes.

The printed summary is short enough to copy (about 40 lines), between two marker lines. It holds, per arm and level: verdict, failed requests, prompt tokens (smallest, median, largest), answers that reached the limit, highest number in progress, paused, peak card memory, peak share of vLLM's memory, `size_vram` against `size`, median and worst time to first token, median tokens/s, seconds taken, missing readings. Below that, the log lines themselves for:

- vLLM: engine version (V1), attention backend, sampling library, memory size in tokens, highest concurrency it reports, tokens per step;
- Ollama: slots, context per slot, layers on the card, whether slot start and release lines exist;
- the impossible load: `size`, `size_vram`, layers on the card, or the error.

## What the reviewer checks before cell 2

| Look at | Expected | If not |
|---|---|---|
| Failed requests, all arms | 0 | stop |
| Prompt tokens | the same in all arms; largest under 3,840 | stop: the arms did not get the same work, or O4 cuts prompts |
| vLLM engine and backend | V1, Triton | stop |
| vLLM in progress at 32 | 32 | stop: the long-answer change does not work |
| vLLM memory in tokens | about 290,000 (calculated) | continue, and correct the expectation before cell 2 |
| Ollama context per slot | 4,096 for O4, 8,192 for O8 | stop: see the `num_ctx` trap |
| Ollama slots working at once | 32, read from the log | stop: the rule cannot be judged |
| Card memory, O8 against O4 at 32 | about 4.5 GiB more (32 x 4,096 tokens x 36 KiB, calculated) | stop |
| Impossible load | partly off the card, or a clear error | if it says "all on the card", stop: the notebook cannot see the limit |
| Answers that reached the limit | vLLM all; Ollama most | Ollama under half: continue, but do not compare the speeds |
| Missing readings | none or a few | many: stop |

## Assumed, to confirm in the check

- Ollama moves part of the model to the processor when memory runs out.
- Ollama's log shows slot start and release lines at the normal log level. If not, set `OLLAMA_DEBUG=1` for all Ollama levels.
- The copy request makes most Ollama answers reach the limit.
- Kaggle ends "Run All" at an exit.

## Script faults fixed after the run (2027-01-01)

None changed a verdict: the fixed script gives the same ones on the saved data.

- Each printed "p50" was the maximum. It is now the median.
- The summary did not find vLLM's backend line, because it searched for other words.
- A vLLM level cut off before all requests were in progress was "does not fit" when its memory was nearly full. By the plan it is "not measured". It did not happen in the run.
- The count of compared prompts included prompts that only one arm had counted.

`results/` holds each level's requests, readings and verdict, the summaries printed again by the fixed script, and `server-lines.txt` with the log lines that matter.

## Changes made while writing the code (2027-01-01)

Before any run, by Sonnet 5.6; for the reviewer of the check.

- **A cut prompt in the Ollama log** is a line with "truncat" other than `truncated = 0`. llama.cpp writes `truncated = 0` every time a slot is released ([server-context.cpp, b11963](https://github.com/ggml-org/llama.cpp/blob/b11963/tools/server/server-context.cpp)), so the plain word would mark every level as cut.
- **Slot lines missing:** the check turns Ollama's debug log on by itself, repeats that level, and the run keeps it on.
- **A cut-off request has no token count,** so the prompt comparison uses the finished requests and the log.
<!-- numcheck: ok: a log message format, not a measured figure -->
