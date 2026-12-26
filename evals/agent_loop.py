"""The agent of #243 as a plain loop that can resume, retry and report progress (#350).

Lines that exist only for one of the three additions end in `# resume`, `# retry` or
`# progress`; `experiments/agent/compare_versions.py` counts them.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path

import agent_steps as st
import book_agent as ba

STEPS = {"think": st.think, "act": st.act, "cite": st.cite}


async def run_loop(
    model: ba.Model,
    backend: ba.ToolBackend,
    question: str,
    *,
    max_steps: int = 4,
    mode: str = "native",
    save_to: Path | None = None,  # resume
    on_step: st.OnStep | None = None,  # progress
) -> ba.AgentRun:
    """Answer `question`; with `save_to`, go on from the last finished step saved there."""
    start = time.perf_counter()
    deps = st.Deps(model, backend, max_steps, mode)
    state = st.new_state(question, deps)
    error = None
    if save_to:  # resume
        state = _load(save_to) or state  # resume
    try:
        while name := st.next_step(state):
            update = await _run_step(name, state, deps)
            state = {**state, **update}
            if save_to:  # resume
                _save(save_to, state)  # resume
            if on_step:  # progress
                on_step(name, update)  # progress
    except Exception as exc:  # a model or transport failure ends this question, not the run
        error = exc
    return st.to_run(question, state, time.perf_counter() - start, error)


async def _run_step(name: str, state: st.AgentState, deps: st.Deps) -> dict:
    tries = st.MAX_TRIES if name == "think" else 1  # retry
    for i in range(1, tries + 1):  # retry
        try:  # retry
            return await STEPS[name](state, deps)
        except Exception as exc:  # retry
            if i == tries or not st.connection_failed(exc):  # retry
                raise  # retry
            await asyncio.sleep(st.FIRST_WAIT * 2 ** (i - 1))  # retry
    raise AssertionError("unreachable")  # retry


def _load(path: Path) -> st.AgentState | None:  # resume
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None  # resume


def _save(path: Path, state: st.AgentState) -> None:  # resume
    """Write beside the old file and swap, so a kill never leaves half a file."""
    part = path.with_suffix(".part")  # resume
    part.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")  # resume
    os.replace(part, path)  # resume
