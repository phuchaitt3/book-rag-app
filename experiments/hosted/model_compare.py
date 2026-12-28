"""Which model, with which settings, should write the answers on the hosted copy (#391)?

The plan, the pass rule and the reasons are in docs/benchmarks/hosted-answer-model.md, written
before any run. The questions and what a right answer must say are in model_compare_questions.json.

Run from a folder whose `.env` holds LLM_API_KEY (never printed or written). `ask` may be stopped
and started again: it skips what is already answered, and stops by itself when the free plan's day
is used up. The three groups have separate allowances, so they can run at the same time:

  python <path>/model_compare.py ask --chunks <chunks.jsonl> --group gpt-oss-20b
  python <path>/model_compare.py ask --chunks <chunks.jsonl> --group gpt-oss-120b
  python <path>/model_compare.py ask --chunks <chunks.jsonl> --group qwen
  python <path>/model_compare.py sheet     # the answers, shuffled and without model names
  python <path>/model_compare.py report    # after the sheet is marked in verdicts.json

`ask --smoke` asks two questions of the first check instead, which are not in the test.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import random
import re
import statistics
import time
import unicodedata
from collections import Counter
from pathlib import Path
from typing import Any

from groq_check import BASE_URL, TESTSET, Passages, Recorder, questions, seconds

from book_rag.providers.errors import LLMError
from book_rag.providers.openai_compat import QWEN25_SAMPLING, OpenAICompatLLM
from book_rag_api.config import Settings
from book_rag_api.prompts import build_messages

HERE = Path(__file__).resolve().parent
RESULTS = HERE / "results" / "model-compare"
SEED = 391
MAX_TOKENS = 2048  # as the hosted copy; an arm may have its own
# Settings each arm sends. Sources: docs/benchmarks/hosted-answer-model.md, "The four arms".
ARMS: dict[str, dict[str, Any]] = {
    "20b-today": {"model": "openai/gpt-oss-20b", "sampling": dict(QWEN25_SAMPLING)},
    "20b-maker": {"model": "openai/gpt-oss-20b", "sampling": {"temperature": 1.0, "top_p": 1.0}},
    "120b": {"model": "openai/gpt-oss-120b", "sampling": {"temperature": 1.0, "top_p": 1.0}},
    "qwen": {
        "model": "qwen/qwen3.8-27b",
        # Without a format, the service puts the thinking into the answer's text.
        "sampling": {"temperature": 1.0, "top_p": 0.95, "reasoning_format": "parsed"},
        # The free plan allows this model 1,000 written tokens a minute (seen 2026-12-27), refuses
        # requests that ask for more, and does not report what is left: so wait a whole minute.
        "max_tokens": 1000,
        "pause_s": 60,
    },
}
GROUPS = {"gpt-oss-20b": ["20b-today", "20b-maker"], "gpt-oss-120b": ["120b"], "qwen": ["qwen"]}
VERDICTS = ("right", "partly", "wrong", "refused")


def load_items() -> list[dict[str, Any]]:
    """The test questions, in one fixed random order, with what a right answer must say."""
    marks = json.loads((HERE / "model_compare_questions.json").read_text(encoding="utf-8"))
    by_id: dict[str, dict[str, Any]] = {}
    for name in ("questions.jsonl", "questions.multi.jsonl"):
        for line in (TESTSET / name).read_text(encoding="utf-8").splitlines():
            row = json.loads(line)
            by_id[row["id"]] = row
    items = []
    for kind in ("one fact", "several passages", "not in the book"):
        for id_, mark in marks[kind].items():
            row = by_id[id_]
            needed = (
                [r["chunk"] for r in row["required"]]
                if kind == "several passages"
                else row["gold_chunks"][:2]
            )
            items.append(
                {
                    "id": id_,
                    "kind": kind,
                    "question": row["question"],
                    "needed": needed,
                    "facts": mark.get("facts") or ([row["answer"]] if needed else []),
                    "needles": mark.get("needles"),
                }
            )
    random.Random(SEED).shuffle(items)
    return items


def plain(text: str) -> str:
    """Lowercase without accents or punctuation: spelling in this 1920 book varies."""
    text = unicodedata.normalize("NFD", text.lower().replace("đ", "d"))
    text = "".join(c for c in text if not unicodedata.combining(c))
    # "5.000" and "5 000" are one number.
    text = re.sub(r"(?<=\d)[.,\s\u00a0\u202f](?=\d{3}\b)", "", text)
    return " " + " ".join(re.findall(r"\w+", text)) + " "


def holds_needles(answer: str, needles: list[list[str]]) -> bool:
    """Every group has one of its spellings in the answer."""
    text = plain(answer)
    return all(any(f" {n} " in text for n in group) for group in needles)


def repeats(answer: str) -> bool:
    """One line, or one run of 8 words, four times or more: a loop, not an answer."""
    lines = Counter(s for line in answer.splitlines() if len(s := line.strip()) > 20)
    words = answer.split()
    runs = Counter(tuple(words[i : i + 8]) for i in range(len(words) - 7))
    return max([*lines.values(), *runs.values()], default=0) >= 4


async def ask(key: str, passages: Passages, item: dict[str, Any], arm: str) -> dict[str, Any]:
    recorder = Recorder()
    config = ARMS[arm]
    llm = OpenAICompatLLM(
        config["model"],
        BASE_URL,
        key,
        "low",
        config.get("max_tokens", MAX_TOKENS),
        recorder,
        config["sampling"],
    )
    chosen = passages.pick(item["question"], item["needed"])
    texts = {r["text"]: n for n, r in passages.rows.items()}
    row: dict[str, Any] = {
        "id": item["id"],
        "kind": item["kind"],
        "arm": arm,
        "asked_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "passages": [texts[c.text] for c in chosen],
        "tries": recorder.tries,
    }
    pieces: list[str] = []
    started = time.monotonic()
    try:
        async for piece in llm.stream(build_messages(item["question"], passages.title, chosen)):
            if not pieces:
                row["first_piece_s"] = round(time.monotonic() - started, 3)
            pieces.append(piece)
    except LLMError as error:
        row["failed_as"] = type(error).__name__
    row["total_s"] = round(time.monotonic() - started, 3)
    row["answer"] = "".join(pieces)
    return row


def answered(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


async def run_group(args: argparse.Namespace) -> None:
    key = Settings().llm_api_key.strip()
    if not key:
        raise SystemExit("LLM_API_KEY is not set")
    passages = Passages(args.chunks)
    out = RESULTS / f"{'smoke-' if args.smoke else ''}{args.group}.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    items = load_items()
    if args.smoke:
        used = questions(168)  # the first check's questions
        items = [{**q, "id": f"smoke{i}"} for i, q in enumerate([used[7], used[10]])]
    done = {(r["id"], r["arm"]) for r in answered(out)}
    misses = 0
    for number, item in enumerate(items):
        arms = GROUPS[args.group]
        # The two arms of one model take turns at going first.
        for arm in arms if number % 2 == 0 else arms[::-1]:
            if (item["id"], arm) in done:
                continue
            row = await ask(key, passages, item, arm)
            last = row["tries"][-1]
            if row.get("failed_as") == "LLMLimitReached":
                wait = last.get("headers", {}).get("retry-after")
                print(f"STOPPED: the day's allowance is used up; retry after {wait} s", flush=True)
                return
            if row.get("failed_as") and last.get("status") != 200:
                # The service, not the answer: ask again on the next start, and never score it.
                misses += 1
                print(item["id"], arm, row["failed_as"], str(last.get("error"))[:200], flush=True)
                if misses >= 5:
                    raise SystemExit("STOPPED: five failed requests")
                await asyncio.sleep(60)
                continue
            with out.open("a", encoding="utf-8", newline="\n") as file:
                file.write(json.dumps(row, ensure_ascii=False) + "\n")
            usage = last.get("usage", {})
            cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens")
            print(
                number + 1, item["id"], arm, last.get("finish_reason"), row.get("first_piece_s"),
                row["total_s"], usage.get("prompt_tokens"), cached,
                usage.get("completion_tokens"), last.get("headers"), flush=True,
            )  # fmt: skip
            reset = seconds(last.get("headers", {}).get("x-ratelimit-reset-tokens", "60s"))
            await asyncio.sleep(max(reset, ARMS[arm].get("pause_s", 0)) + 1)
    print("DONE: every question of this group has a row, except the failures above", flush=True)


def all_rows() -> dict[tuple[str, str], dict[str, Any]]:
    rows = [r for group in GROUPS for r in answered(RESULTS / f"{group}.jsonl")]
    return {(r["id"], r["arm"]): r for r in rows}


def write_sheet() -> None:
    """One block per question: what a right answer must say, then the answers in random order."""
    rows = all_rows()
    rng = random.Random(SEED + 1)
    codes: dict[str, list[str]] = {}
    text = []
    for number, item in enumerate(load_items(), 1):
        arms = [a for a in ARMS if (item["id"], a) in rows]
        rng.shuffle(arms)
        facts = "; ".join(item["facts"]) or "(the book does not say: a right answer says so)"
        text.append(f"## {number}. {item['question']}\n\nMust say: {facts}\n")
        for letter, arm in zip("abcd", arms, strict=False):
            codes[f"{number}{letter}"] = [item["id"], arm]
            text.append(f"**{number}{letter}.** {rows[item['id'], arm]['answer'].strip()}\n")
    (RESULTS / "sheet.md").write_text("\n".join(text), encoding="utf-8", newline="\n")
    (RESULTS / "sheet-key.json").write_text(json.dumps(codes, indent=0), encoding="utf-8")
    print(f"{len(codes)} answers in {RESULTS / 'sheet.md'}")


def interval(differences: list[int], level: float) -> tuple[float, float]:
    """Paired bootstrap interval, in points."""
    rng = random.Random(SEED)
    n = len(differences)
    means = sorted(sum(rng.choices(differences, k=n)) / n * 100 for _ in range(10_000))
    cut = (1 - level) / 2
    return round(means[int(cut * 10_000)], 1), round(means[int((1 - cut) * 10_000) - 1], 1)


def compare(good: dict[tuple[str, str], bool], a: str, b: str, level: float) -> dict[str, Any]:
    """Arm `b` minus arm `a` on the questions both answered."""
    ids = sorted(i for i, arm in good if arm == a and (i, b) in good)
    differences = [int(good[i, b]) - int(good[i, a]) for i in ids]
    return {
        "questions": len(ids),
        "points": round(sum(differences) / len(ids) * 100, 1),
        "level": level,
        "interval": interval(differences, level),
        "only_first": differences.count(-1),
        "only_second": differences.count(1),
    }


def write_report() -> None:
    rows = all_rows()
    items = {i["id"]: i for i in load_items()}
    codes = json.loads((RESULTS / "sheet-key.json").read_text(encoding="utf-8"))
    marks = json.loads((RESULTS / "verdicts.json").read_text(encoding="utf-8"))
    unmarked = sorted(set(codes) - set(marks))
    unknown = sorted(c for c, v in marks.items() if v["verdict"] not in VERDICTS)
    if unmarked or unknown:
        raise SystemExit(f"not marked: {unmarked}; unknown verdict: {unknown}")
    verdict = {tuple(codes[code]): v["verdict"] for code, v in marks.items()}
    evidence = {k: v for k, v in verdict.items() if items[k[0]]["kind"] != "not in the book"}
    good = {k: v == "right" for k, v in evidence.items()}
    report: dict[str, Any] = {"arms": {}}
    checked = agree = 0
    for arm in ARMS:
        mine = {i: r for (i, a), r in rows.items() if a == arm}
        shown = [v for (_, a), v in evidence.items() if a == arm]
        absent = [v for k, v in verdict.items() if k[1] == arm and k not in evidence]
        used = [u for r in mine.values() if (u := r["tries"][-1].get("usage"))]
        firsts = [r["first_piece_s"] for r in mine.values() if "first_piece_s" in r]
        report["arms"][arm] = {
            "asked": len(mine),
            "with_evidence": dict(Counter(shown)),
            "not_in_book_refused": absent.count("right"),
            "not_in_book_asked": len(absent),
            "cut_off": sum(r["tries"][-1].get("finish_reason") == "length" for r in mine.values()),
            "empty": sum(not r["answer"].strip() for r in mine.values()),
            "loops": sum(repeats(r["answer"]) for r in mine.values()),
            "first_piece_s_median": statistics.median(firsts),
            "first_piece_s_p90": sorted(firsts)[int(0.9 * (len(firsts) - 1))],
            "total_s_median": statistics.median(r["total_s"] for r in mine.values()),
            "tokens_median": statistics.median(u["total_tokens"] for u in used),
        }
        for id_, row in mine.items():
            if needles := items[id_]["needles"]:
                checked += 1
                agree += holds_needles(row["answer"], needles) == good[id_, arm]
    report["reader_and_word_check_agree"] = [agree, checked]
    report["settings"] = compare(good, "20b-today", "20b-maker", 0.95)
    report["models"] = {
        f"{b} minus {a}": compare(good, a, b, 0.975)
        for a in ("20b-today", "20b-maker")
        for b in ("120b", "qwen")
    } | {"qwen minus 120b": compare(good, "120b", "qwen", 0.975)}
    text = json.dumps(report, ensure_ascii=False, indent=1)
    (RESULTS / "report.json").write_text(text + "\n", encoding="utf-8")
    print(text)


def main() -> None:
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    asking = commands.add_parser("ask")
    asking.add_argument("--chunks", type=Path, required=True)
    asking.add_argument("--group", choices=GROUPS, required=True)
    asking.add_argument("--smoke", action="store_true")
    commands.add_parser("sheet")
    commands.add_parser("report")
    args = parser.parse_args()
    if args.command == "ask":
        asyncio.run(run_group(args))
    elif args.command == "sheet":
        write_sheet()
    else:
        write_report()


if __name__ == "__main__":
    main()
