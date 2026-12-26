"""The agent of #243 as a LangGraph graph that can resume, retry and report progress (#350).

Same steps and same interface as `agent_loop.py`; the additions use LangGraph's own checkpointer,
retry policy and streaming. Lines that exist only for one addition carry its tag, as there.
"""

from __future__ import annotations

import time
from contextlib import AsyncExitStack
from pathlib import Path

import agent_steps as st
import book_agent as ba
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver  # resume
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langgraph.types import RetryPolicy  # retry


async def _think(state: st.AgentState, runtime: Runtime[st.Deps]) -> dict:
    return await st.think(state, runtime.context)


async def _act(state: st.AgentState, runtime: Runtime[st.Deps]) -> dict:
    return await st.act(state, runtime.context)


async def _cite(state: st.AgentState, runtime: Runtime[st.Deps]) -> dict:
    return await st.cite(state, runtime.context)


def _route(state: st.AgentState) -> str:
    return st.next_step(state) or END


RETRY = RetryPolicy(  # retry
    max_attempts=st.MAX_TRIES,  # retry
    initial_interval=st.FIRST_WAIT,  # retry
    jitter=False,  # retry
    retry_on=st.connection_failed,  # retry
)  # retry

BUILDER = StateGraph(st.AgentState, context_schema=st.Deps)
BUILDER.add_node("think", _think, retry_policy=RETRY)
BUILDER.add_node("act", _act)
BUILDER.add_node("cite", _cite)
for source in (START, "think", "act", "cite"):
    BUILDER.add_conditional_edges(source, _route, ["think", "act", "cite", END])


async def run_graph(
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
    config = {"configurable": {"thread_id": "question"}}  # resume
    async with AsyncExitStack() as stack:  # resume
        saver = None  # resume
        if save_to:  # resume
            saver = await stack.enter_async_context(  # resume
                AsyncSqliteSaver.from_conn_string(str(save_to))  # resume
            )  # resume
        graph = BUILDER.compile(checkpointer=saver)
        todo = state
        if saver and (saved := (await graph.aget_state(config)).values):  # resume
            state, todo = saved, None  # resume
        try:
            async for kind, data in graph.astream(
                todo,
                config,  # resume
                context=deps,
                stream_mode=["updates", "values"],
                durability="sync" if saver else None,  # resume
            ):
                if kind == "values":
                    state = data
                elif on_step:  # progress
                    for name, update in data.items():  # progress
                        on_step(name, update)  # progress
        except Exception as exc:  # a model or transport failure ends this question, not the run
            error = exc
    return st.to_run(question, state, time.perf_counter() - start, error)
