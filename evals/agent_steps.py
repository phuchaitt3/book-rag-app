"""The steps both agent versions of #350 run: think, act, cite.

`agent_loop.py` (plain Python) and `agent_graph.py` (LangGraph) differ only in how they run these
steps. Everything the two share is here or in `book_agent.py`: prompt, tools, step cap, passage
numbers, which step comes next, and which failures are worth another try.

The state is one JSON-friendly dict, so either version can save it after a step and a new process
can go on from there. `book_agent.run_agent` keeps the same facts in local variables.
"""

from __future__ import annotations

import urllib.error
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, TypedDict

import book_agent as ba

MAX_TRIES = 3
FIRST_WAIT = 0.5  # seconds before the second try; doubles after that

OnStep = Callable[[str, dict[str, Any]], None]


class AgentState(TypedDict):
    messages: list[dict[str, Any]]
    pending: list[dict[str, Any]]  # tool calls the model asked for and that have not run yet
    tool_calls: list[dict[str, Any]]
    seen: list[str]
    steps: int
    model_calls: int
    capped: bool
    answer: str | None
    cited: list[str]
    citations: list[str] | None  # None until the cite step has run


@dataclass(frozen=True)
class Deps:
    """What the steps need but must not save: the model, the tools and the settings."""

    model: ba.Model
    backend: ba.ToolBackend
    max_steps: int = 4
    mode: str = "native"


def new_state(question: str, deps: Deps) -> AgentState:
    system = ba.SYSTEM_PROMPT.format(max_steps=deps.max_steps)
    if deps.mode == "json":
        system += ba.JSON_PROTOCOL
    return AgentState(
        messages=[{"role": "system", "content": system}, {"role": "user", "content": question}],
        pending=[],
        tool_calls=[],
        seen=[],
        steps=0,
        model_calls=0,
        capped=False,
        answer=None,
        cited=[],
        citations=None,
    )


def next_step(state: AgentState) -> str | None:
    """The name of the step to run now, or None when the question is finished."""
    if state["pending"]:
        return "act"
    if state["answer"] is None:
        return "think"
    return "cite" if state["citations"] is None else None


async def think(state: AgentState, deps: Deps) -> dict[str, Any]:
    """One model call: it asks for tools or it answers."""
    force = state["steps"] >= deps.max_steps
    messages = list(state["messages"])
    if force:
        messages.append({"role": "user", "content": ba.FORCE_ANSWER})
    reply = await deps.model.reply(messages, None if force else ba.tool_specs(deps.backend))
    update = {"messages": messages, "model_calls": state["model_calls"] + 1, "capped": force}
    if force or not reply.tool_calls:
        return {**update, "answer": reply.content}
    messages.append(ba._assistant_message(reply, deps.mode))
    pending = [
        {"name": c.name, "arguments": c.arguments}
        for c in reply.tool_calls[: ba.MAX_CALLS_PER_TURN]
    ]
    return {**update, "steps": state["steps"] + 1, "pending": pending}


async def act(state: AgentState, deps: Deps) -> dict[str, Any]:
    """One tool call. One per step, so a resumed run does not repeat a finished call."""
    call = ba.ToolCall(**state["pending"][0])
    passages, record = _passages(state), ba.AgentRun("")
    text = await ba._execute(call, deps.backend, passages, record)
    return {
        "messages": [*state["messages"], ba._tool_message(call, text, deps.mode)],
        "pending": state["pending"][1:],
        "tool_calls": [*state["tool_calls"], *record.tool_calls],
        "seen": passages.ids,
    }


async def cite(state: AgentState, deps: Deps) -> dict[str, Any]:
    """The server's citation strings for the passages the answer names."""
    cited = ba._cited_ids(state["answer"] or "", _passages(state))
    if not cited:
        return {"cited": [], "citations": []}
    result = await deps.backend.call("cite", {"chunk_ids": cited})
    return {"cited": cited, "citations": [c["citation"] for c in result.get("citations", [])]}


def connection_failed(exc: Exception) -> bool:
    """A lost or refused connection. urllib wraps a refused one in URLError."""
    reason = exc.reason if isinstance(exc, urllib.error.URLError) else exc
    return isinstance(reason, ConnectionError)


def to_run(
    question: str, state: AgentState, seconds: float, error: Exception | None
) -> ba.AgentRun:
    return ba.AgentRun(
        question=question,
        answer=state["answer"] or "",
        steps=state["steps"],
        model_calls=state["model_calls"],
        tool_calls=state["tool_calls"],
        seen=state["seen"],
        cited=state["cited"],
        citations=state["citations"] or [],
        capped=state["capped"],
        error=f"{type(error).__name__}: {error}" if error else None,
        seconds=seconds,
    )


def _passages(state: AgentState) -> ba.Passages:
    passages = ba.Passages()
    passages.ids = list(state["seen"])
    return passages
