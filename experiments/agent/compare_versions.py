"""What the plain loop and the LangGraph version of the agent cost, and how their results differ.

The limits these numbers are judged against were posted on issue #350 before the code was written.

  uv run python experiments/agent/compare_versions.py lines
  uv run python experiments/agent/compare_versions.py size
  uv run python experiments/agent/compare_versions.py imports
  uv run python experiments/agent/compare_versions.py overhead
  uv run python experiments/agent/compare_versions.py diff <results a> <results b>  # a minus b

`overhead` runs the 4-step question of the kill tests with a scripted model that answers at once.
"""

from __future__ import annotations

import ast
import asyncio
import importlib
import importlib.metadata as metadata
import io
import json
import re
import statistics
import subprocess
import sys
import tempfile
import time
import tokenize
from collections import Counter
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
EVALS = ROOT / "evals"
for folder in (EVALS, ROOT / "apps" / "api" / "tests"):
    sys.path.insert(0, str(folder))

VERSIONS = {"loop": ("agent_loop", "run_loop"), "graph": ("agent_graph", "run_graph")}
TAGS = ("resume", "retry", "progress")
SEED = 243
REPEATS = 200


def show(**row: Any) -> None:
    print(json.dumps(row, ensure_ascii=False), flush=True)


# ---------------------------------------------------------------- lines


def code_lines(source: str) -> dict[int, str]:
    """Line number to tag ("base" without one) of each line that holds code."""
    docstrings: set[int] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            first = node.body[0] if node.body else None
            if (
                isinstance(first, ast.Expr)
                and isinstance(first.value, ast.Constant)
                and isinstance(first.value.value, str)
            ):
                docstrings.update(range(first.lineno, (first.end_lineno or first.lineno) + 1))
    skip = {
        tokenize.COMMENT,
        tokenize.NL,
        tokenize.NEWLINE,
        tokenize.INDENT,
        tokenize.DEDENT,
        tokenize.ENDMARKER,
    }
    lines: dict[int, str] = {}
    tags: dict[int, str] = {}
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type == tokenize.COMMENT:
            found = re.search(rf"# ({'|'.join(TAGS)})$", token.string)
            if found:
                tags[token.start[0]] = found[1]
        elif token.type not in skip:
            for n in range(token.start[0], token.end[0] + 1):
                if n not in docstrings:
                    lines[n] = "base"
    return {n: tags.get(n, "base") for n in lines}


def lines() -> None:
    totals = {}
    for version, (module, _) in VERSIONS.items():
        counted = Counter(code_lines((EVALS / f"{module}.py").read_text(encoding="utf-8")).values())
        totals[version] = counted.total()
        show(version=version, total=counted.total(), **{t: counted[t] for t in ("base", *TAGS)})
    change = 100 * (totals["graph"] / totals["loop"] - 1)
    show(graph_against_loop_pct=round(change, 1), limit_pct=-20)


# ---------------------------------------------------------------- installed size


def lock_packages(text: str) -> dict[str, str]:
    return dict(re.findall(r'^\[\[package\]\]\nname = "([^"]+)"\nversion = "([^"]+)"', text, re.M))


def size() -> None:
    """The packages that #587 added to the lockfile and that are installed here."""
    found = subprocess.run(
        ["git", "log", "-1", "--format=%H", "--grep=LangGraph as a development", "origin/main"],
        capture_output=True,
        text=True,
        cwd=ROOT,
        check=True,
    ).stdout.strip()
    old, new = (
        lock_packages(
            subprocess.run(
                ["git", "show", f"{commit}:uv.lock"],
                capture_output=True,
                encoding="utf-8",
                cwd=ROOT,
                check=True,
            ).stdout
        )
        for commit in (f"{found}~1", found)
    )
    rows = {}
    for name in sorted(new.keys() - old.keys()):
        try:
            files = metadata.distribution(name).files or []
        except metadata.PackageNotFoundError:
            rows[name] = None  # locked for another system only
            continue
        paths = {Path(str(f.locate())) for f in files if "__pycache__" not in str(f)}
        rows[name] = sum(p.stat().st_size for p in paths if p.is_file())
    show(
        commit=found[:7],
        packages=len(rows),
        installed=sum(v is not None for v in rows.values()),
        megabytes=round(sum(v or 0 for v in rows.values()) / 1e6, 1),
        changed_versions=sorted(n for n in old.keys() & new.keys() if old[n] != new[n]),
        kilobytes_each={n: v and round(v / 1e3) for n, v in rows.items()},
    )


# ---------------------------------------------------------------- import time


def imports(repeats: int = 10) -> None:
    """Seconds a new process needs to import each version, in turn, after one unmeasured round."""
    taken: dict[str, list[float]] = {v: [] for v in VERSIONS}
    code = (
        "import sys, time; sys.path.insert(0, sys.argv[1]); start = time.perf_counter(); "
        "__import__(sys.argv[2]); print(time.perf_counter() - start)"
    )
    for i in range(repeats + 1):
        for version, (module, _) in VERSIONS.items():
            out = subprocess.run(
                [sys.executable, "-c", code, str(EVALS), module],
                capture_output=True,
                text=True,
                check=True,
            ).stdout
            if i:
                taken[version].append(float(out))
    for version, seconds in taken.items():
        show(version=version, **spread([1000 * s for s in seconds]))


# ---------------------------------------------------------------- added time per question


def spread(ms: Sequence[float]) -> dict[str, float]:
    cuts = statistics.quantiles(ms, n=20)
    return {
        "median_ms": round(statistics.median(ms), 2),
        "p95_ms": round(cuts[-1], 2),
        "min_ms": round(min(ms), 2),
        "runs": len(ms),
    }


async def overhead() -> None:
    """Both versions in turn on the same question, with and without saving."""
    import agent_eval
    import agent_kill_child as child

    class NoLog(child.Calls):  # type: ignore[misc, name-defined]
        def run(self, name: str) -> None:
            pass

    calls = NoLog(Path(), "none")
    runs: dict[str, Callable[..., Any]] = {
        v: getattr(importlib.import_module(m), f) for v, (m, f) in VERSIONS.items()
    }
    taken: dict[tuple[str, bool], list[float]] = {(v, s): [] for s in (True, False) for v in runs}
    show(hardware=agent_eval.hardware())
    with tempfile.TemporaryDirectory() as folder:
        for i in range(REPEATS + 5):
            for (version, saving), ms in taken.items():
                save_to = Path(folder) / f"{version}-{i}" if saving else None
                start = time.perf_counter()
                run = await runs[version](
                    child.Model(calls), child.Backend(calls), "q?", save_to=save_to
                )
                elapsed = 1000 * (time.perf_counter() - start)
                if run.error or run.steps != 4 or run.answer != child.ANSWER:
                    raise RuntimeError(f"{version} did not finish the question: {run}")
                if i >= 5:  # the first rounds warm up
                    ms.append(elapsed)
    for (version, saving), ms in taken.items():
        show(version=version, saving=saving, **spread(ms))
    for saving in (True, False):
        added = [g - p for g, p in zip(taken["graph", saving], taken["loop", saving], strict=True)]
        show(graph_minus_loop=True, saving=saving, **spread(added), limit_ms=100)

    from agent_graph import BUILDER
    from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

    opened, compiled = [], []
    with tempfile.TemporaryDirectory() as folder:
        for i in range(REPEATS):
            start = time.perf_counter()
            async with AsyncSqliteSaver.from_conn_string(str(Path(folder) / str(i))) as saver:
                await saver.setup()
                middle = time.perf_counter()
                BUILDER.compile(checkpointer=saver)
                compiled.append(1000 * (time.perf_counter() - middle))
            opened.append(1000 * (time.perf_counter() - start) - compiled[-1])
    show(part_of_graph="open, set up and close the SQLite file", **spread(opened))
    show(part_of_graph="compile the graph", **spread(compiled))


# ---------------------------------------------------------------- paired differences


def diff(path_a: str, path_b: str) -> None:
    """a minus b on the same questions, with a 95% bootstrap interval over questions."""
    import agent_eval

    def rows(path: str) -> list[dict[str, Any]]:
        results = json.loads(Path(path).read_text(encoding="utf-8"))["results"]
        (arm,) = results.values()
        return list(arm)

    a, b = rows(path_a), rows(path_b)
    if [r["pair"] for r in a] != [r["pair"] for r in b]:
        raise SystemExit("the two files do not hold the same questions")
    show(a=Path(path_a).name, b=Path(path_b).name, questions=len(a))
    for key, scale in {"both_seen": 100, "both_cited": 100, "seconds": 1, "tool_calls": 1}.items():
        values = agent_eval.paired_diff(
            [scale * float(r[key]) for r in a], [scale * float(r[key]) for r in b], SEED
        )
        show(what=key, mean=round(values[0], 2), ci95=[round(v, 2) for v in values[1:]])
    show(
        same_answer=sum(x["answer"] == y["answer"] for x, y in zip(a, b, strict=True)),
        same_queries=sum(x["queries"] == y["queries"] for x, y in zip(a, b, strict=True)),
        same_passages_count=sum(x["seen"] == y["seen"] for x, y in zip(a, b, strict=True)),
    )


if __name__ == "__main__":
    command, *args = sys.argv[1:]
    if command == "overhead":
        asyncio.run(overhead())
    else:
        {"lines": lines, "size": size, "imports": imports, "diff": diff}[command](*args)
