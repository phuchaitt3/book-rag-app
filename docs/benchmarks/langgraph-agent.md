# LangGraph against a plain loop for the tool-using agent (#350)

**Decision: LangGraph is removed.** The same agent was written twice, once as a plain Python loop and once as a LangGraph graph, and both can resume after a crash, retry a lost connection and report progress. On 40 questions they gave the same 40 answers through the same searches. LangGraph met all six limits set beforehand, but neither of the two reasons to keep it: it needed **71 lines of our own code against 52** (36.5% more, where at least 20% fewer was required), and the loop passed every test the graph passed.

The limits were [written on the issue](https://github.com/phuchaitt3/book-rag-app/issues/350#issuecomment-8094675905) before the code, the dependency and the run.

## When is LangGraph worth it, and when is a plain loop enough?

**A plain loop is enough** when one process runs one agent that takes one step at a time, as here. *Measured:* resume, retry and progress together took 22 lines in the loop and 24 in the graph, so the framework saved nothing on the features it is known for.

**LangGraph starts to be worth testing** when the agent needs something that is long or risky to write by hand. None of these was tested here; the first three are *documented* by LangGraph, and that they would pay off is our *inference*:

- **A person approves a step in the middle**, perhaps hours later. A graph can [pause for outside input and go on later](https://docs.langchain.com/oss/python/langgraph/interrupts).
- **Steps run in parallel and one can fail.** The results of the finished ones [are kept](https://docs.langchain.com/oss/python/langgraph/checkpointers) and not run again.
- **Going back to an earlier step** and trying another way from there, or saving state in Postgres, for which a ready saver exists. The same page recommends SQLite, used here, for experiments and local work.
- **Several agents or many routes**, where a drawn graph is easier to follow than nested code (*inference only*).

**It is not a way to get better answers.** *Measured:* with the same prompt, tools and model, every answer was identical.

**What it does not do for you** (*measured or seen while building*):

- The question's state had to become one saveable dictionary instead of local variables. Both versions needed that, so it is shared code and the line counts hide it.
- An interrupted step runs again from its start. Only one tool call per step stops a finished call from repeating; that design is ours, not LangGraph's.
- Saving each step before the next one starts needs `durability="sync"`. The default, `async`, can lose the newest step in a crash.
- Its default retry rule does not retry a refused connection to Ollama, because `urllib` reports it as a `URLError`. Both versions use our own rule.

This agrees with [Anthropic's advice](https://www.anthropic.com/engineering/building-effective-agents) to start with direct model calls and add a framework only when it is needed. Both sources are vendors, and no independent measured comparison was found.

## The limits

| # | Limit | Result | Met |
|---|---|---|---|
| 1 | Passes every test the loop passes | same shared tests, all pass for both | yes |
| 2 | Killed during each model and tool call, a new process ends with the same result and repeats no finished step | 11 of 11 kill points, both versions | yes |
| 3 | Both passages found, graph minus loop: 95% interval above -10 points | 0.0 points (0.0 to 0.0), with each model | yes, see below |
| 4 | Added time per 4-step question with saving on: median at most 100 ms | 47 ms (95th percentile 56 ms, 100 runs) | yes |
| 5 | The app's runtime packages and all locked versions unchanged, CI passes | unchanged; #587 merged with its checks passing | yes |
| 6 | No network connection of its own without tracing settings | none | yes |

| Reason to keep it (one is enough) | Result | Holds |
|---|---|---|
| A. The loop fails a resume, retry or progress test that the graph passes | the loop passes all of them | no |
| B. The graph needs at least 20% fewer lines | 36.5% more | no |

LangGraph is removed because of reason B, whose 20% was our own judgement. The value does not matter here: any rule that asks for fewer lines gives the same decision. With 52 lines in the loop, the graph would have had to fit in 41.

## The 40 questions

Order: loop, graph, loop again, each a full pass. n = 40 questions per pass; 95% bootstrap intervals (10,000 resamples of questions, seed 243).

| Model | Pass | Both passages found | Both cited | Searches and reads per question | Seconds per question |
|---|---|---|---|---|---|
| `qwen2.5:0.5b-instruct` | loop | 0% (0–0) | 0% (0–0) | 0 | 2.9 (1.8–4.1) |
| | graph | 0% (0–0) | 0% (0–0) | 0 | 1.8 (1.2–2.5) |
| | loop again | 0% (0–0) | 0% (0–0) | 0 | 1.8 (1.2–2.4) |
| `qwen2.5:3b-instruct` | loop | 42.5% (27.5–57.5) | 27.5% (15.0–42.5) | 2.0 (1.6–2.5) | 11.2 (9.4–13.1) |
| | graph | 42.5% (27.5–57.5) | 27.5% (15.0–42.5) | 2.0 (1.6–2.5) | 11.0 (9.3–12.8) |
| | loop again | 42.5% (27.5–57.5) | 27.5% (15.0–42.5) | 2.0 (1.6–2.5) | 10.8 (9.2–12.6) |

- **The 0.5B model, which the app ships, never searched.** It answered all 40 questions from its own memory, so it found no passages, and limit 3 passes there without testing anything. The 3B model searched in every question, so its result is the one that carries limit 3. This was foreseen after a 3-question trial and [written down](https://github.com/phuchaitt3/book-rag-app/issues/350#issuecomment-8095827170) before the full run.
- **The zero-width interval** comes from 40 identical pairs. It shows the same behaviour on these questions; it is not a general proof.
- **Time:** the graph took 0.18 s less per question than the first loop pass (-0.56 to +0.20) and 0.18 s more than the second (-0.03 to +0.44). The 47 ms it adds cannot be seen next to the model's own time.
- One question per pass ended in an error 500 from the model server, the same one in all passes of a model. It counts as a miss. The cause was not looked into.

## What each version costs

| | Loop | Graph |
|---|---|---|
| Lines of our own code, not shared | 52 | 71 |
| of these: basic running | 30 | 47 |
| resume / retry / progress | 11 / 8 / 3 | 13 / 7 / 4 |
| Median time of a scripted 4-step question, saving on | 6.4 ms | 53.9 ms |
| the same, saving off | 0.3 ms | 10.3 ms |
| Import time in a new process, median of 10 | 0.20 s | 1.72 s |
| Packages added | 0 | 21 (14.0 MB) |

- Lines leave out blank lines, comments and docstrings. 24 lines are the same in both files; without them it is 28 against 47.
- The graph opens its SQLite file and builds the graph for every question. That is about 9 of its 54 ms, so keeping them open would not change limit 4.
- 21 packages is over the 15 that was guessed as "too many" beforehand. This did not decide anything.

## Conditions

| Item | Value |
|---|---|
| Machine | desktop PC: Intel Core i3-8100 (4 cores), 16 GB of memory, GTX 1060 6 GB at 120 W, Windows 10; Docker with 4 processors and 8.3 GB |
| Models | through Ollama, temperature 0, context 8192, JSON actions, at most 4 tool steps, replies capped at 512 tokens |
| Versions | `langgraph` 1.3.6, `langgraph-checkpoint-sqlite` 3.2.0 |
| Questions | the 40 two-part questions of [agent-eval.md](agent-eval.md), seed 243 |
| Book | the same PDF, now 390 chunks instead of 392, because #508 drops chunks that only repeat the one before |
| Search | hybrid, no reranker, vectors in Postgres |
| Saving | on for both versions, after every step |
| Date | 2026-12-26 |

The reply cap is new. Without it, the 0.5B model wrote on one question until the 300 s limit; the app caps its answers at 512 tokens for the same reason.

## Limits of this result

- One author wrote both versions, so the line counts depend on that author's style. The shared tests limit this but do not remove it.
- One small agent, one book, one machine. A larger agent could give another line count.
- Not tested: parallel steps, human approval, several servers sharing saved state, a power cut.
- During the timing runs (n = 100 runs per version; import time n = 10) other programs used 16 to 21% of the processors, mostly the virus scanner. The two versions ran in turn, so both were affected.
- Do not compare the times or hit rates with the first benchmark: other machine, other search code, and a reply cap.

## Code and results

Both versions, their tests and the comparison script are at commit [`0d0e7ea`](https://github.com/phuchaitt3/book-rag-app/tree/0d0e7ea5b567fb45ae5efe5c181214b2cc983101), which holds the code after the decision removed it: `evals/agent_loop.py`, `evals/agent_graph.py`, `evals/agent_steps.py`, `apps/api/tests/test_agent_versions.py`, `experiments/agent/compare_versions.py`. The runs used commit `bcdfbaa`, which has the same agent code.

Results: [experiments/agent/results](../../experiments/agent/results) (`agent-eval-350-*.json`, `350-overhead.txt`, `350-static.txt`).

To run it again, at that commit:

```sh
docker compose -f experiments/agent/compose.yaml up -d --build
uv run python experiments/agent/load_book.py <folder of the PDF> <file name>  # prints BOOK_ID
export BOOK_ID=<uuid> MODE=json NUM_PREDICT=512 MODEL=qwen2.5:3b-instruct \
  DATABASE_URL=postgresql://bookrag:bookrag@127.0.0.1:55350/bookrag \
  MCP_DATABASE_URL=postgresql+asyncpg://bookrag:bookrag@127.0.0.1:55350/bookrag \
  OLLAMA_URL=http://127.0.0.1:55351
ARMS=loop LABEL=loop-1 uv run python evals/agent_eval.py   # then ARMS=graph, then ARMS=loop again
uv run python experiments/agent/compare_versions.py overhead   # also: lines, size, imports, diff
```
