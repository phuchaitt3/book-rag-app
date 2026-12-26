"""Resume, retry and progress of the two agent versions of #350: the same tests for both.

The limits were written on the issue before the code. What the versions share with the first loop
is tested in test_book_agent.py.
"""

import asyncio
import importlib
import json
import os
import socket
import sys
import urllib.error
from collections.abc import Sequence
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[3]
CHILD = Path(__file__).with_name("agent_kill_child.py")
for folder in (ROOT / "evals", CHILD.parent):
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))

import agent_kill_child as child  # noqa: E402
import book_agent as ba  # noqa: E402

VERSIONS = {"loop": ("agent_loop", "run_loop"), "graph": ("agent_graph", "run_graph")}


@pytest.fixture(params=VERSIONS)
def version(request: pytest.FixtureRequest) -> str:
    return str(request.param)


@pytest.fixture
def run_version(version: str) -> Any:
    module, function = VERSIONS[version]
    return getattr(importlib.import_module(module), function)


@pytest.fixture
def steps(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    return importlib.import_module("agent_steps")


async def in_child(version: str, folder: Path, point: str) -> tuple[int | None, str]:
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        str(CHILD),
        version,
        str(folder / "saved"),
        str(folder / "log"),
        point,
        stdout=asyncio.subprocess.PIPE,
        env={k: v for k, v in os.environ.items() if not k.startswith(("LANGSMITH", "LANGCHAIN"))},
    )
    out, _ = await process.communicate()
    return process.returncode, out.decode()


async def test_a_killed_run_goes_on_from_the_last_finished_step(
    version: str, tmp_path: Path
) -> None:
    """Killed in the middle of every model, tool and cite call in turn, then started again."""
    at_once = asyncio.Semaphore(3)

    async def kill_and_resume(point: str) -> tuple[dict[str, Any], list[str]]:
        folder = tmp_path / point
        folder.mkdir()
        async with at_once:
            if point != "none":
                assert (await in_child(version, folder, point))[0] == 9
            code, out = await in_child(version, folder, "none")
        assert code == 0
        return json.loads(out), (folder / "log").read_text(encoding="utf-8").split("\n")[:-1]

    unbroken, *resumed = await asyncio.gather(
        *(kill_and_resume(p) for p in ["none", *child.POINTS])
    )

    assert unbroken[0]["answer"] == child.ANSWER and unbroken[0]["error"] is None
    assert len(unbroken[0]["tool_calls"]) == 5 and len(unbroken[0]["citations"]) == 2
    for point, (run, log) in zip(child.POINTS, resumed, strict=True):
        assert run == unbroken[0], point
        finished = [line for line in log if line.startswith("end ")]
        assert sorted(finished) == sorted(set(finished)), f"{point}: a finished step ran again"
        assert log.count(f"start {point}") == 2, point
        assert [x for x in log if x.startswith("end ")] == [
            x for x in unbroken[1] if x.startswith("end ")
        ], point


async def test_a_finished_question_is_not_run_again(run_version: Any, tmp_path: Path) -> None:
    log = tmp_path / "log"
    calls = child.Calls(log, "none")
    model, backend = child.Model(calls), child.Backend(calls)

    first = await run_version(model, backend, "q?", save_to=tmp_path / "saved")
    before = log.read_text()
    again = await run_version(model, backend, "q?", save_to=tmp_path / "saved")

    assert again.answer == first.answer and again.citations == first.citations
    assert log.read_text() == before


class Flaky:
    """Fails with the given errors first, then answers."""

    def __init__(self, errors: Sequence[Exception]) -> None:
        self._errors = list(errors)
        self.calls = 0

    async def reply(self, messages: Any, tools: Any) -> ba.ModelReply:
        self.calls += 1
        if self._errors:
            raise self._errors.pop(0)
        return ba.ModelReply("done")


REFUSED = urllib.error.URLError(ConnectionRefusedError("refused"))  # what urllib raises


async def test_a_lost_connection_to_the_model_is_tried_again(
    run_version: Any, tmp_path: Path
) -> None:
    model = Flaky([ConnectionResetError("reset"), REFUSED])

    run = await run_version(model, child.Backend(child.Calls(tmp_path / "log", "none")), "q?")

    assert run.answer == "done" and run.error is None and model.calls == 3


@pytest.mark.parametrize(
    ("error", "calls"), [(REFUSED, 3), (TimeoutError("300 s"), 1), (ValueError("bad reply"), 1)]
)
async def test_three_tries_for_a_lost_connection_and_one_for_other_errors(
    run_version: Any, tmp_path: Path, error: Exception, calls: int
) -> None:
    model = Flaky([error] * 5)

    run = await run_version(model, child.Backend(child.Calls(tmp_path / "log", "none")), "q?")

    assert model.calls == calls and run.answer == ""
    assert run.error == f"{type(error).__name__}: {error}"


async def test_the_caller_hears_of_each_step_before_the_next_one_starts(
    run_version: Any, tmp_path: Path
) -> None:
    log = tmp_path / "log"
    calls = child.Calls(log, "none")
    heard: list[tuple[str, int]] = []

    def on_step(name: str, update: dict[str, Any]) -> None:
        heard.append((name, log.read_text(encoding="utf-8").count("start ")))
        assert update

    await run_version(child.Model(calls), child.Backend(calls), "q?", on_step=on_step)

    names = ["think", "act", "think", "act", "act", "think", "act", "think", "act", "think", "cite"]
    assert heard == [(name, i + 1) for i, name in enumerate(names)]


async def test_no_connection_leaves_the_process(
    run_version: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """LangGraph brings LangChain's tracing client; without its settings it must stay silent."""
    for key in [k for k in os.environ if k.startswith(("LANGSMITH", "LANGCHAIN"))]:
        monkeypatch.delenv(key)
    looked_up: list[Any] = []

    def refuse(*args: Any, **kwargs: Any) -> Any:
        looked_up.append(args)
        raise OSError("no network in this test")

    monkeypatch.setattr(socket, "getaddrinfo", refuse)
    calls = child.Calls(tmp_path / "log", "none")

    run = await run_version(
        child.Model(calls), child.Backend(calls), "q?", save_to=tmp_path / "saved"
    )
    await asyncio.sleep(1)  # a tracing client sends from a background thread

    assert run.answer == child.ANSWER and looked_up == []
