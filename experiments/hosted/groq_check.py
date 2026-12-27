"""One check of the hosted answer model against the real service (#168, #23).

Sends the app's own prompt through the app's own adapter to Groq and records, for each answer:
the time to the first piece, the total time, the tokens (thinking included), why it stopped and
the service's limit headers. Afterwards it sends a few questions at once, to see the refusals.

Decided before the run: the 512-token limit is enough if no answer of the 24 stops for length and
none is empty. 24 clean answers bound the share of cut-off ones below about 12% (95%), no more.

The passages are not the app's search result: each question gets the passages that hold its
evidence plus those sharing the most words with it, 6 in all, as the app sends. So this measures
the service, not the answer quality of the whole app.

Run from a folder whose `.env` holds LLM_API_KEY; the key is never printed or written:

  uv run python <path>/groq_check.py --chunks <chunks.jsonl> --out <first.json>
  uv run python <path>/groq_check.py --chunks <chunks.jsonl> --out <second.json> \\
    --long <first.json> --max-tokens 2048 --burst 0

Rule for the second run, set before it: the new limit is the smallest of 1024, 1536 and 2048 that
is at least 1.25 times the longest answer.

`chunks.jsonl` comes from experiments/book-testset/fetch_book.py (a public-domain book).
"""

from __future__ import annotations

import argparse
import asyncio
import http.client
import json
import math
import platform
import random
import re
import statistics
import time
import urllib.error
import urllib.request
import uuid
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from book_rag.providers.errors import LLMError, LLMTimeout, LLMUnavailable
from book_rag.providers.openai_compat import (
    USER_AGENT,
    OpenAICompatLLM,
    error_for_status,
    parse_retry_after,
)
from book_rag.retrieval import RetrievedChunk
from book_rag_api.config import Settings
from book_rag_api.prompts import build_messages

HERE = Path(__file__).resolve().parent
TESTSET = HERE.parent / "book-testset"
BASE_URL = "https://api.groq.com/openai"
MODEL = "openai/gpt-oss-20b"
TOP_K = 6
# Broad requests, where a long answer is natural: the ones most likely to meet the length limit.
BROAD = [
    ("Tóm tắt chi tiết cuộc khởi nghĩa của Hai Bà Trưng.", "Trưng"),
    ("Kể lại đầy đủ các lần quân Nguyên sang đánh nước ta và kết quả từng lần.", "Mông-cổ"),
    ("Hãy liệt kê và giải thích những việc vua Lê Thánh-tông đã làm.", "Thánh-tông"),
    ("Giải thích thật kỹ vì sao nhà Hồ mất nước, nêu từng nguyên nhân.", "Quí-ly"),
]

# The second run (`--long`): how long is an answer that is not cut off? Requests to retell a part of
# a chapter, each with 6 passages of that chapter in a row, and the questions the first run cut.
CHAPTERS = [
    "Nhà Triệu", "Bắc Thuộc lần thứ ba", "Nhà Lý", "Giặc nhà Nguyên - I",
    "Giặc nhà Nguyên - II", "Nhà Hồ", "Mười năm đánh quân Tàu", "Nhà Lê",
]  # fmt: skip
RETELL = "Kể lại thật chi tiết những việc xảy ra trong phần này của chương {}."


def words(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower())


class Passages:
    """The book's passages, ranked by shared words (rare ones count more)."""

    def __init__(self, path: Path) -> None:
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
        self.rows = {int(r["ordinal"]): r for r in rows}
        self.bags = {n: Counter(words(r["text"])) for n, r in self.rows.items()}
        self.seen_in: Counter[str] = Counter(w for bag in self.bags.values() for w in bag)
        self.title = str(rows[0]["book_title"])

    def pick(self, question: str, needed: list[int]) -> list[RetrievedChunk]:
        query = set(words(question))

        def score(n: int) -> float:
            return sum(
                math.log(len(self.bags) / self.seen_in[w]) for w in query & set(self.bags[n])
            )

        ranked = sorted(self.bags, key=score, reverse=True)
        chosen = needed[:TOP_K] + [n for n in ranked if n not in needed]
        return [
            RetrievedChunk(
                id=uuid.uuid4(),
                text=self.rows[n]["text"],
                page=None,
                section_path=self.rows[n]["section_path"],
            )
            for n in sorted(chosen[:TOP_K], key=score, reverse=True)
        ]


class Recorder:
    """Posts as the app's adapter does, and keeps what the adapter does not pass on."""

    def __init__(self) -> None:
        self.tries: list[dict[str, Any]] = []

    def __call__(
        self, url: str, payload: dict[str, Any], headers: dict[str, str]
    ) -> Iterator[bytes]:
        info: dict[str, Any] = {"max_tokens": payload["max_tokens"]}
        self.tries.append(info)
        request = urllib.request.Request(
            url,
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json", "User-Agent": USER_AGENT, **headers},
            method="POST",
        )
        started = time.monotonic()
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                info["status"] = response.status
                info["headers"] = limit_headers(response.headers)
                for line in response:
                    self.read_event(line, info, started)
                    yield line
        except urllib.error.HTTPError as error:
            body = error.read()
            info["status"] = error.code
            info["headers"] = limit_headers(error.headers)
            info["error"] = hide_account(body.decode("utf-8", errors="replace"))[:600]
            wait = parse_retry_after(error.headers.get("Retry-After"))
            raise error_for_status(error.code, body, wait) from error
        except (OSError, http.client.HTTPException) as error:
            # As the app's adapter reports it. No status, even if the reply had begun: the
            # connection failed, not the answer, so model_compare.py asks again later.
            info["status"] = None
            info["error"] = repr(error)
            cause = error.reason if isinstance(error, urllib.error.URLError) else error
            if isinstance(cause, TimeoutError):
                raise LLMTimeout("answer model did not reply in time") from error
            raise LLMUnavailable(f"no connection to the answer model: {cause!r}") from error

    @staticmethod
    def read_event(line: bytes, info: dict[str, Any], started: float) -> None:
        text = line.decode("utf-8", errors="replace").strip()
        if not text.startswith("data:") or text.endswith("[DONE]"):
            return
        event = json.loads(text[5:])
        usage = event.get("usage") or (event.get("x_groq") or {}).get("usage")
        if usage:
            info["usage"] = usage
        for choice in event.get("choices", []):
            if (choice.get("delta") or {}).get("reasoning"):
                info.setdefault("first_thought_s", round(time.monotonic() - started, 3))
            if choice.get("finish_reason"):
                info["finish_reason"] = choice["finish_reason"]


def limit_headers(headers: Any) -> dict[str, str]:
    return {
        k.lower(): v
        for k, v in headers.items()
        if k.lower().startswith("x-ratelimit") or k.lower() == "retry-after"
    }


def hide_account(text: str) -> str:
    return re.sub(r"\borg_\w+", "org_...", text)


async def ask(
    key: str, passages: Passages, item: dict[str, Any], model: str, max_tokens: int = 512
) -> dict[str, Any]:
    recorder = Recorder()
    llm = OpenAICompatLLM(model, BASE_URL, key, "low", max_tokens, recorder)
    messages = build_messages(
        item["question"], passages.title, passages.pick(item["question"], item["needed"])
    )
    row: dict[str, Any] = {**item, "tries": recorder.tries}
    pieces: list[str] = []
    started = time.monotonic()
    try:
        async for piece in llm.stream(messages):
            if not pieces:
                row["first_piece_s"] = round(time.monotonic() - started, 3)
            pieces.append(piece)
    except LLMError as error:
        row["failed_as"] = type(error).__name__
    row["total_s"] = round(time.monotonic() - started, 3)
    row["answer"] = "".join(pieces)
    return row


def questions(seed: int) -> list[dict[str, Any]]:
    rng = random.Random(seed)

    def read(name: str) -> list[dict[str, Any]]:
        lines = (TESTSET / name).read_text(encoding="utf-8").splitlines()
        return [json.loads(line) for line in lines]

    single = read("questions.jsonl")
    items = [
        {"kind": "one fact", "question": q["question"], "needed": q["gold_chunks"][:2]}
        for q in rng.sample([q for q in single if q["kind"] == "blind"], 10)
    ]
    items += [
        {
            "kind": "several passages",
            "question": q["question"],
            "needed": [r["chunk"] for r in q["required"]],
        }
        for q in rng.sample(read("questions.multi.jsonl"), 6)
    ]
    items += [
        {"kind": "not in the book", "question": q["question"], "needed": []}
        for q in rng.sample([q for q in single if q["kind"] == "unanswerable"], 4)
    ]
    return items


def seconds(value: str) -> float:
    """Groq writes a reset time as "1m2.5s" or "830ms"."""
    units = {"h": 3600.0, "m": 60.0, "s": 1.0, "ms": 0.001}
    return sum(float(n) * units[u] for n, u in re.findall(r"([\d.]+)(ms|h|m|s)", value))


def long_requests(passages: Passages, first_run: Path) -> list[dict[str, Any]]:
    rows = json.loads(first_run.read_text(encoding="utf-8"))["rows"]
    items = [
        {k: row[k] for k in ("kind", "question", "needed")}
        for row in rows
        if row["tries"][-1].get("finish_reason") == "length"
    ]
    for name in CHAPTERS:
        inside = [n for n, r in passages.rows.items() if r["section_path"].endswith(f": {name}")]
        items.append({"kind": "retell", "question": RETELL.format(name), "needed": inside[:TOP_K]})
    return items


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--chunks", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--burst", type=int, default=4)
    parser.add_argument("--seed", type=int, default=168)
    parser.add_argument("--max-tokens", type=int, default=512)
    parser.add_argument("--long", type=Path, help="result of the first run: do the second run")
    args = parser.parse_args()
    key = Settings().llm_api_key.strip()
    if not key:
        raise SystemExit("LLM_API_KEY is not set")
    passages = Passages(args.chunks)
    items = long_requests(passages, args.long) if args.long else questions(args.seed)
    for question, name in [] if args.long else BROAD:
        about = [n for n, r in passages.rows.items() if name.lower() in r["text"].lower()]
        ranked = sorted(about, key=lambda n: -passages.rows[n]["text"].lower().count(name.lower()))
        items.append({"kind": "broad", "question": question, "needed": ranked[:TOP_K]})

    rows = []
    for number, item in enumerate(items, 1):
        row = await ask(key, passages, item, MODEL, args.max_tokens)
        rows.append(row)
        last = row["tries"][-1]
        tokens = last.get("usage", {}).get("completion_tokens")
        print(number, item["kind"], last.get("status"), last.get("finish_reason"), end=" ")
        print(row.get("first_piece_s"), row["total_s"], tokens, flush=True)
        # Wait until the minute's tokens are back, so that these figures hold no refusals.
        await asyncio.sleep(
            seconds(last.get("headers", {}).get("x-ratelimit-reset-tokens", "60s")) + 1
        )

    await asyncio.sleep(60)
    started = time.monotonic()
    burst = await asyncio.gather(
        *(ask(key, passages, i, MODEL, args.max_tokens) for i in items[: args.burst])
    )
    burst_s = round(time.monotonic() - started, 1)
    refusals = {
        "wrong key": await ask("gsk_wrong", passages, items[0], MODEL),
        "unknown model": await ask(key, passages, items[0], "openai/no-such-model"),
    }

    answered = [r for r in rows if r["answer"]]
    used = [r["tries"][-1]["usage"] for r in rows if "usage" in r["tries"][-1]]
    report = {
        "date": time.strftime("%Y-%m-%d"),
        "model": MODEL,
        "max_tokens": args.max_tokens,
        "machine": f"{platform.system()} PC at home, over the internet",
        "summary": {
            "asked": len(rows),
            "answered": len(answered),
            "stopped_for_length": sum(
                r["tries"][-1].get("finish_reason") == "length" for r in rows
            ),
            "empty": len(rows) - len(answered),
            "first_piece_s_median": statistics.median(r["first_piece_s"] for r in answered),
            "first_piece_s_max": max(r["first_piece_s"] for r in answered),
            "total_s_median": statistics.median(r["total_s"] for r in answered),
            "prompt_tokens_median": statistics.median(u["prompt_tokens"] for u in used),
            "prompt_tokens_max": max(u["prompt_tokens"] for u in used),
            "completion_tokens_median": statistics.median(u["completion_tokens"] for u in used),
            "completion_tokens_max": max(u["completion_tokens"] for u in used),
        },
        "burst": {"at_once": args.burst, "all_done_s": burst_s, "rows": burst},
        "refusals": refusals,
        "rows": rows,
    }
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(report["summary"], indent=1))


if __name__ == "__main__":
    asyncio.run(main())
