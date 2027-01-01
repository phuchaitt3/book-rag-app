"""Experiments share code through experiments/shared/, not by borrowing from each other (#668)."""

import ast
import base64
import functools
import hashlib
import importlib.util
import io
import re
import subprocess
import sys
import tarfile
import tomllib
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[3]
SHARED = ROOT / "experiments" / "shared"
SPECS = "scripts/kaggle_kernels/"
CODE = (".py", ".sh", ".tmpl")

# Files that borrowed from another experiment before experiments/shared/ existed. Do not add a name:
# move the step into experiments/shared/ instead (its README.md).
EXCEPTIONS = {
    "experiments/bm25-options/bm25_lib.py",
    "experiments/bm25-options/quality.py",
    "experiments/bm25-options/quality_corpus.py",
    "experiments/e2e/fts_accent_sql.py",
    "experiments/e2e/fts_scale.py",
    "experiments/far-context/run.py",
    "experiments/index-settings/full.py",
    "experiments/index-settings/judge.py",
    "experiments/index-settings/screen.py",
    "experiments/index-settings/tuned_search.py",
    "experiments/pages/hit_at_k.py",
    "experiments/qdrant-compare/compare.py",
    "experiments/qdrant-compare/compare_lib.py",
    "experiments/qdrant-compare/driver.py",
    "experiments/qdrant-graph-links/links.py",
    "experiments/qdrant-keyword/books_spread.py",
    "experiments/qdrant-keyword/kw_quality.py",
    "experiments/qdrant-keyword/speed.py",
    "experiments/qdrant-ships/judge.py",
    "experiments/qdrant-ships/programs.py",
    "experiments/qdrant-ships/ships.py",
    "experiments/qdrant-ships/ships_lib.py",
    "experiments/retrieval-sweep/sweep.py",
    "experiments/retrieval-sweep/sweep_lib.py",
    "experiments/scaling/checks.py",
    "experiments/scaling/up.sh",
    "experiments/upload-limit/wait.py",
    "scripts/kaggle_kernels/bm25_options.toml",
    "scripts/kaggle_kernels/index_settings.toml",
    "scripts/kaggle_kernels/qdrant_compare.toml",
    "scripts/kaggle_kernels/qdrant_graph_links.toml",
    "scripts/kaggle_kernels/qdrant_keyword.toml",
    "scripts/kaggle_kernels/qdrant_ships.toml",
}


def _load(path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(path.stem, path)
    assert spec is not None
    assert spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


kaggle_run = _load(ROOT / "scripts" / "kaggle_run.py")
steps = _load(SHARED / "kaggle_steps.py")
measuring = _load(SHARED / "measuring.py")


# ---------------------------------------------------------------- no borrowing


def tracked() -> list[str]:
    """Files of the experiments and the notebook settings, new ones not yet added included."""
    command = ["git", "ls-files", "-co", "--exclude-standard", "experiments", SPECS]
    out = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return [f for f in out.splitlines() if (ROOT / f).is_file()]


def folder_of(path: str) -> str | None:
    """The experiment a repository path belongs to; None for shared code and the rest."""
    parts = PurePosixPath(path).parts
    if len(parts) < 3 or parts[0] != "experiments" or parts[1] == "shared":
        return None
    return parts[1]


def borrowed_by_python(path: str, text: str, files: list[str]) -> set[str]:
    """Other experiments' scripts that a script imports, or names as a path to a .py file."""
    own = folder_of(path)
    owners: dict[str, set[str]] = {}  # script name -> the experiments that have one
    for f in files:
        if f.endswith(".py") and (folder := folder_of(f)):
            owners.setdefault(PurePosixPath(f).stem, set()).add(folder)
    here = {name for name, folders in owners.items() if own in folders}

    found = set()
    for node in ast.walk(ast.parse(text)):
        modules: list[str] = []
        if isinstance(node, ast.Import):
            modules = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and not node.level:
            modules = [f"{node.module}.{a.name}" for a in node.names]
        elif isinstance(node, ast.Constant) and re.fullmatch(r"[\w./-]+\.py", str(node.value)):
            named = PurePosixPath(str(node.value))
            elsewhere = owners.get(named.stem, set()) - {own}
            if elsewhere and (named.stem not in here or elsewhere & set(named.parts)):
                found.add(named.stem)
        for module in modules:
            first, *rest = module.split(".")
            if first == "experiments" and rest:
                if rest[0] not in (own, "shared"):
                    found.add(module)
            elif first in owners and first not in here:
                found.add(first)
    return found


def borrowed_by_shell(path: str, text: str) -> set[str]:
    """Other experiments' scripts that a shell, Compose or Docker file names, comments left out."""
    lines = "\n".join(x for x in text.splitlines() if not x.lstrip().startswith("#"))
    scripts = re.findall(r"(?:experiments|\.\.)/([\w-]+)/[\w./-]*\.(?:py|sh)\b", lines)
    imports = re.findall(r"PYTHONPATH=\S*?(?:experiments|\.\.)/([\w-]+)", lines)
    experiments = {p.name for p in (ROOT / "experiments").iterdir() if p.is_dir()}
    return ({*scripts, *imports} & experiments) - {folder_of(path), "shared"}


def borrowed_by_spec(path: str, text: str, files: list[str]) -> set[str]:
    """Other experiments whose code a notebook packs.

    The notebook belongs to the experiment that has its template or, with the shared template, to
    the one the settings file is named after.
    """
    spec = tomllib.loads(text)
    own = folder_of(spec["template"]) or PurePosixPath(path).stem.replace("_", "-")
    packed: set[str] = set()
    for source in spec["files"]:
        packed |= {f for f in files if f.startswith(source)} if source.endswith("/") else {source}
    return {folder for f in packed if f.endswith(CODE) and (folder := folder_of(f))} - {own}


def borrowed(path: str, text: str, files: list[str]) -> set[str]:
    if path.startswith(SPECS):
        return borrowed_by_spec(path, text, files) if path.endswith(".toml") else set()
    if path.endswith(".py"):
        return borrowed_by_python(path, text, files)
    if path.endswith((".sh", ".yaml", ".yml")) or "Dockerfile" in path:
        return borrowed_by_shell(path, text)
    return set()


def test_a_new_experiment_does_not_borrow_code() -> None:
    files = tracked()
    found = {
        f: sorted(b) for f in files if (b := borrowed(f, (ROOT / f).read_text("utf-8"), files))
    }
    new = {f: b for f, b in found.items() if f not in EXCEPTIONS}
    assert not new, f"{new}: move the shared step into experiments/shared/ (see its README.md)"
    assert not EXCEPTIONS - set(found), "remove these from EXCEPTIONS: they no longer borrow"


FILES = [
    "experiments/old/bench.py",
    "experiments/old/judge.py",
    "experiments/old/questions.jsonl",
    "experiments/new-one/run.py",
    "experiments/new-one/judge.py",
    "experiments/new-one/results/bench.json",  # a result named like the other's script
    "experiments/shared/measuring.py",
]


@pytest.mark.parametrize(
    "line, expected",
    [
        ("import bench", {"bench"}),
        ("def f():\n    from bench import say", {"bench"}),
        ("from experiments.old import bench", {"experiments.old.bench"}),
        ("load(ROOT / 'experiments' / 'old' / 'bench.py')", {"bench"}),
        ("run(['python', '../old/judge.py'])", {"judge"}),
        ("import judge", set()),  # its own file of that name
        ("run(['python', 'judge.py'])", set()),
        ("import json, measuring", set()),
        ("open(HERE.parent / 'old' / 'questions.jsonl')", set()),  # saved data
        ("'''As in ../old/bench.py.'''", set()),
    ],
)
def test_borrowing_in_python(line: str, expected: set[str]) -> None:
    assert borrowed_by_python("experiments/new-one/run.py", line, FILES) == expected


@pytest.mark.parametrize(
    "line, expected",
    [
        ("python ../load/setup_data.py", {"load"}),
        ("uv run python experiments/load/setup_data.py", {"load"}),
        ("PYTHONPATH=../load python run.py", {"load"}),
        ("# as in ../load/up.sh", set()),
        ("python experiments/cache/run.py", set()),  # its own
        ("- ../book-testset/questions.jsonl:/questions.jsonl:ro", set()),  # saved data
        ("- ../../infra/db/init.sql:/init.sql", set()),
    ],
)
def test_borrowing_in_shell_and_compose(line: str, expected: set[str]) -> None:
    assert borrowed_by_shell("experiments/cache/up.sh", line) == expected


@pytest.mark.parametrize(
    "template, source, expected",
    [
        ("shared", "experiments/old/bench.py", {"old"}),
        ("shared", "experiments/old/", {"old"}),
        ("old", "experiments/new-one/run.py", {"new-one"}),
        ("shared", "experiments/old/questions.jsonl", set()),  # saved data
        ("shared", "experiments/new-one/", set()),
        ("shared", "experiments/shared/measuring.py", set()),
    ],
)
def test_borrowing_in_a_notebook(template: str, source: str, expected: set[str]) -> None:
    text = f'template = "experiments/{template}/notebook.py.tmpl"\n[files]\n"{source}" = "x"\n'
    assert borrowed_by_spec(SPECS + "new_one.toml", text, FILES) == expected


# ---------------------------------------------------------------- the shared notebook


@functools.cache  # gzip stores the time, so a second archive can have another checksum
def qdrant_archive() -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        tar.addfile(tarfile.TarInfo("qdrant"), io.BytesIO())
    return buf.getvalue()


def execute(script: str, folder: Path, monkeypatch: pytest.MonkeyPatch) -> list[object]:
    """Run a built notebook with its folders under `folder` and nothing installed or downloaded.

    Returns the commands it would have run and the addresses it would have read, in order.
    """
    seen: list[object] = []

    def fake_run(cmd, **kw):
        seen.append(cmd if isinstance(cmd, str) else [str(c) for c in cmd])
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    def fake_open(url, **kw):
        seen.append(url)
        return io.BytesIO(qdrant_archive())

    (folder / "working").mkdir(parents=True)
    monkeypatch.setenv("UV_PROJECT_ENVIRONMENT", "")
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.setattr(subprocess, "run", fake_run)
    monkeypatch.setattr(urllib.request, "urlopen", fake_open)
    try:
        exec(compile(script, "script.py", "exec"), {"__name__": "__main__"})
    except SystemExit as stop:
        assert not stop.code, stop.code  # the earlier notebooks also exit on success
    place = folder.as_posix()
    return [
        [c.replace("\\", "/").replace(place, "") for c in cmd]
        if isinstance(cmd, list)
        else cmd.replace("\\", "/").replace(place, "")
        for cmd in seen
    ]


def moved(text: str, folder: Path) -> str:
    """The same code with Kaggle's folders under `folder`, and the fake download's checksum."""
    # /tmp first: on Linux `folder` is itself under /tmp
    text = re.sub(r'(?<=")/tmp/', f"{folder.as_posix()}/tmp/", text)
    text = text.replace("/kaggle/working", f"{folder.as_posix()}/working")
    return re.sub(r'(?<=")[0-9a-f]{64}(?=")', hashlib.sha256(qdrant_archive()).hexdigest(), text)


def bundle(files: dict[str, str]) -> str:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, text in files.items():
            zf.writestr(name, text)
    return base64.b64encode(buf.getvalue()).decode()


def shared_notebook(folder: Path, steps_text: str, values: dict[str, str]) -> str:
    text = moved((SHARED / "notebook.py.tmpl").read_text("utf-8"), folder)
    for name, value in values.items():
        text = text.replace(f"__{name}__", value)
    return text.replace("__BUNDLE__", bundle({"kaggle_steps.py": moved(steps_text, folder)}))


def test_the_shared_notebook_runs_the_earlier_commands(tmp_path: Path, monkeypatch) -> None:
    """Against the notebook of qdrant-ships, which ran on Kaggle; only the Qdrant version moved."""
    earlier = moved(
        (ROOT / "experiments/qdrant-ships/kaggle_ships.py.tmpl").read_text("utf-8"),
        tmp_path / "old",
    )
    earlier = earlier.replace("__BUNDLE__", bundle({})).replace("__ARGS__", "--tag x --steps 5")
    with monkeypatch.context() as patch:
        old = execute(earlier, tmp_path / "old", patch)

    text = (SHARED / "kaggle_steps.py").read_text("utf-8")
    text = text.replace('QDRANT = "1.21.0"', 'QDRANT = "1.20.0"')
    values = {
        "SCRIPT": "ships.py",
        "ARGS": "--tag x --steps 5",
        "NEEDS": "postgres app qdrant apt:redis-server apt:util-linux-extra",
        "PACKAGES": "pyarrow huggingface_hub",
    }
    monkeypatch.delitem(sys.modules, "kaggle_steps", raising=False)
    with monkeypatch.context() as patch:
        new = execute(shared_notebook(tmp_path / "new", text, values), tmp_path / "new", patch)
    sys.modules.pop("kaggle_steps", None)
    assert len(old) > 10
    assert new == old


def test_a_notebook_without_the_app_uses_the_machines_python(tmp_path: Path, monkeypatch) -> None:
    values = {"SCRIPT": "run.py", "ARGS": "", "NEEDS": "apt:jq", "PACKAGES": "numpy"}
    text = (SHARED / "kaggle_steps.py").read_text("utf-8")
    python = sys.executable.replace("\\", "/")
    monkeypatch.delitem(sys.modules, "kaggle_steps", raising=False)
    with monkeypatch.context() as patch:
        seen = execute(shared_notebook(tmp_path, text, values), tmp_path, patch)
    sys.modules.pop("kaggle_steps", None)
    assert seen == [
        "apt-get update -y",
        "DEBIAN_FRONTEND=noninteractive apt-get install -y jq",
        f"{python} -m pip install -q numpy",
        [python, "run.py", "--out", "/working/results"],
    ]


def test_an_unknown_need_stops_before_any_install(tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="postgress"):
        steps.run(tmp_path, "run.py", "", "postgress", "")


def test_a_failed_setup_command_or_checksum_stops_the_run(tmp_path: Path, monkeypatch) -> None:
    with pytest.raises(SystemExit, match="setup failed"):
        steps.sh("exit 3")
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: io.BytesIO(b"other"))
    with pytest.raises(SystemExit, match="does not match"):
        steps.qdrant(folder=tmp_path / "q")
    assert not (tmp_path / "q").exists()


def test_the_shared_versions_are_the_apps() -> None:
    docker = (ROOT / "infra/db/Dockerfile").read_text("utf-8")
    assert f"pgvector/pgvector:{steps.PGVECTOR}-pg17" in docker
    assert f"postgresql-17-pg-textsearch={steps.PG_TEXTSEARCH}+" in docker
    assert f"qdrant/qdrant:v{steps.QDRANT}@" in (ROOT / "compose.yaml").read_text("utf-8")
    assert steps.QDRANT in steps.QDRANT_RELEASES


def test_the_settings_template_builds_a_notebook(tmp_path: Path, monkeypatch) -> None:
    text = (SHARED / "kernel_template.toml").read_text("utf-8")
    text = text.replace("experiments/my-experiment/run.py", "experiments/cache/run.py")
    (tmp_path / "cache.toml").write_text(text, encoding="utf-8")
    monkeypatch.setattr(kaggle_run, "KERNELS", kaggle_run.load_kernels(tmp_path))
    monkeypatch.setattr(kaggle_run, "BUILD", tmp_path / "build")
    out = kaggle_run.build("my-experiment-smoke", None, "someone")
    script = (out / "script.py").read_text("utf-8")
    compile(script, "script.py", "exec")
    assert 'script="run.py", args="""--limit 100 --tag smoke"""' in script
    assert 'needs="app qdrant"' in script


def test_every_notebook_gets_a_value_for_each_placeholder() -> None:
    for name, spec in kaggle_run.KERNELS.items():
        text = spec["template"].read_text("utf-8")
        wanted = set(re.findall(r"__[A-Z][A-Z_]*__", text))
        assert wanted <= {"__BUNDLE__", "__COMMIT__", *spec["vars"]}, name


def test_a_missing_value_stops_the_build(tmp_path: Path, monkeypatch) -> None:
    (tmp_path / "t.tmpl").write_text('"__ARGS__"', encoding="utf-8")
    spec = {"template": tmp_path / "t.tmpl", "files": {}, "prompts_as": "p", "slug": "s"}
    monkeypatch.setattr(kaggle_run, "KERNELS", {"x": spec})
    monkeypatch.setattr(kaggle_run, "BUILD", tmp_path / "build")
    with pytest.raises(SystemExit, match="__ARGS__"):
        kaggle_run.build("x", None, "someone")


# ---------------------------------------------------------------- the measuring helpers


def test_the_measuring_helpers_give_the_earlier_results(monkeypatch) -> None:
    # its dataclass looks the module up there
    monkeypatch.setitem(sys.modules, "bench_lib", ModuleType("bench_lib"))
    earlier = _load(ROOT / "experiments/pgvector-scale/bench_lib.py")
    for n in (1, 7, 150, 5000):
        values = [float((i * 7919) % 1009) for i in range(n)]
        assert measuring.summarize(values, 2) == earlier.summarize(values, 2)
        for q in (0.5, 0.95, 0.99):
            assert measuring.percentile(values, q) == earlier.percentile(values, q)
            assert measuring.percentile_interval(values, q) == earlier.percentile_interval(
                values, q
            )
    assert measuring.summarize([], 3) == earlier.summarize([], 3)
    text = "model name : A\nphysical id : 0\ncore id : 0\n\nmodel name : A\nphysical id : 0\n"
    for case in (text, text + "core id : 1\n", ""):
        assert measuring.cpu_info(case) == earlier.cpu_info(case)
