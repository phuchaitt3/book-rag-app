"""One agent run in a process of its own, for the kill tests of #350 (test_agent_versions.py).

    python agent_kill_child.py <version> <save_to> <log> <point>

The scripted model and tools write "start X" and "end X" to the log around every call. The process
ends itself without any cleanup in the middle of call <point>; "none" lets the run finish and
prints it. The model decides from the messages alone, so a new process can carry on.
"""

import asyncio
import dataclasses
import json
import os
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "evals"))

import book_agent as ba  # noqa: E402

SCRIPT = [
    [("search_book", {"query": "one"})],
    [("search_book", {"query": "two"}), ("get_passage", {"chunk_id": "1", "context": 1})],
    [("search_book", {"query": ""})],  # the tool answers with an error
    [("search_book", {"query": "three"})],
]
ANSWER = "Alpha [1], gamma [3]."


class Calls:
    def __init__(self, log: Path, point: str) -> None:
        self._log, self._point = log, point

    def run(self, name: str) -> None:
        self._write(f"start {name}")
        if name == self._point:
            os._exit(9)  # no cleanup, no flushing, other threads die too
        self._write(f"end {name}")

    def _write(self, line: str) -> None:
        with self._log.open("a", encoding="utf-8") as f:
            f.write(line + "\n")


class Model:
    def __init__(self, calls: Calls) -> None:
        self._calls = calls

    async def reply(self, messages: list[dict[str, Any]], tools: Any) -> ba.ModelReply:
        turn = sum(m["role"] == "assistant" for m in messages)
        self._calls.run(f"model-{turn}")
        if tools is None or turn == len(SCRIPT):
            return ba.ModelReply(ANSWER)
        return ba.ModelReply("", tuple(ba.ToolCall(n, a) for n, a in SCRIPT[turn]))


class Backend:
    def __init__(self, calls: Calls) -> None:
        self._calls = calls

    def specs(self) -> list[dict[str, Any]]:
        return [{"name": "search_book", "input_schema": {}}]

    async def call(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        query = str(arguments.get("query", ""))
        self._calls.run(f"{name}-{query}" if name == "search_book" else name)
        if name == "cite":
            return {"citations": [{"citation": f"p. {c}"} for c in arguments["chunk_ids"]]}
        if name == "get_passage":
            return {"passage": passage("one"), "before": [passage("zero")], "after": []}
        if not query:
            raise ba.ToolFailed("query is empty")
        return {"passages": [passage(query), passage(f"{query}-b")]}


def passage(name: str) -> dict[str, Any]:
    return {"chunk_id": f"id-{name}", "section": None, "page": 1, "text": f"Văn bản {name}"}


POINTS = [f"model-{i}" for i in range(5)] + [
    "search_book-one",
    "search_book-two",
    "get_passage",
    "search_book-",
    "search_book-three",
    "cite",
]


async def main() -> None:
    version, save_to, log, point = sys.argv[1:]
    if version == "loop":
        from agent_loop import run_loop as run
    else:
        from agent_graph import run_graph as run
    calls = Calls(Path(log), point)
    done = await run(Model(calls), Backend(calls), "Câu hỏi?", save_to=Path(save_to))
    print(json.dumps({**dataclasses.asdict(done), "seconds": 0}))


if __name__ == "__main__":
    asyncio.run(main())
