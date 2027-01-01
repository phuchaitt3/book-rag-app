import base64
import importlib.util
import io
import json
import subprocess
import sys
import zipfile
from pathlib import Path
from types import ModuleType

import pytest

PATH = Path(__file__).resolve().parents[3] / "scripts" / "kaggle_run.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("kaggle_run", PATH)
    assert spec is not None
    assert spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


kaggle_run = _load()


def test_build_embeds_bundle_and_writes_private_gpu_metadata(tmp_path: Path, monkeypatch) -> None:
    prompts = tmp_path / "prompts.jsonl"
    prompts.write_text('{"id": "x"}\n')
    monkeypatch.setattr(kaggle_run, "BUILD", tmp_path / "build")
    out = kaggle_run.build("serving", prompts, "someone")
    meta = json.loads((out / "kernel-metadata.json").read_text())
    assert meta["id"] == "someone/book-rag-serving-bench"
    assert meta["title"].replace(" ", "-") == "book-rag-serving-bench"
    assert meta["is_private"] and meta["enable_gpu"] and meta["enable_internet"]
    script = (out / "script.py").read_text()
    assert "__BUNDLE__" not in script and "__COMMIT__" not in script
    encoded = script.split('BUNDLE = "', 1)[1].split('"', 1)[0]
    names = zipfile.ZipFile(io.BytesIO(base64.b64decode(encoded))).namelist()
    assert sorted(names) == ["concurrency_bench.py", "measure.py", "prompts.jsonl"]
    compile(script, "script.py", "exec")  # the generated kernel is valid Python


def test_limit_keeps_the_first_prompts(tmp_path: Path) -> None:
    prompts = tmp_path / "prompts.jsonl"
    prompts.write_text("".join(f'{{"id": "{x}"}}{chr(10)}' for x in "abc"))
    encoded = kaggle_run.make_bundle({}, prompts, "prompts.jsonl", limit=2)
    bundle = zipfile.ZipFile(io.BytesIO(base64.b64decode(encoded)))
    assert bundle.read("prompts.jsonl").decode().splitlines() == ['{"id": "a"}', '{"id": "b"}']


def test_a_folder_stands_for_its_tracked_files() -> None:
    files = kaggle_run.with_folders({"uv.lock": "lock", "scripts/kaggle_kernels/": "x/"})
    assert files["uv.lock"] == "lock"
    assert files["scripts/kaggle_kernels/fair.toml"] == "x/fair.toml"
    with pytest.raises(SystemExit):
        kaggle_run.with_folders({"no-such-folder/": "x/"})


def test_kernel_runs_only_a_checksummed_ollama() -> None:
    for name in ("serving", "fair"):
        template = kaggle_run.KERNELS[name]["template"].read_text(encoding="utf-8")
        assert "install.sh" not in template and "| sh" not in template
        assert "OLLAMA_SHA256" in template and "does not match the pin" in template


def test_fair_kernels_build_valid_python(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(kaggle_run, "BUILD", tmp_path / "build")
    for name, mode in (("fair-smoke", "smoke"), ("fair", "full")):
        script = (kaggle_run.build(name, None, "someone") / "script.py").read_text()
        assert f'MODE = "{mode}"' in script
        compile(script, "script.py", "exec")


def test_flashinfer_probe_and_its_helper_are_valid_python(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(kaggle_run, "BUILD", tmp_path / "build")
    out = kaggle_run.build("flashinfer-probe", None, "someone")
    script = (out / "script.py").read_text(encoding="utf-8")
    compile(script, "script.py", "exec")
    # The helper is a string in the kernel, so compiling the kernel does not check it.
    helper = script.split("UNIT = r'''", 1)[1].split("'''", 1)[0]
    compile(helper, "unit.py", "exec")


def _done(stdout: str = "", code: int = 0) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess([], code, stdout=stdout)


def test_push_goes_through_the_guard(tmp_path: Path, monkeypatch) -> None:
    calls: list[tuple[str, ...]] = []

    def fake(*args: str, capture: bool = False) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        return _done(code=3)

    monkeypatch.setattr(kaggle_run, "guard", fake)
    assert kaggle_run.push(tmp_path, 60, ["--no-wait"]) == 3
    assert calls[0][:3] == ("push", "-p", str(tmp_path))
    assert calls[0][-3:] == ("--run-timeout", "60", "--no-wait")


def test_a_short_cpu_run_gets_ten_more_minutes() -> None:
    assert kaggle_run.cpu_limit_s(3) == 13 * 60
    assert kaggle_run.cpu_limit_s(25) == 50 * 60


def test_missing_guard_pushes_nothing(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(kaggle_run, "GUARD", tmp_path / "absent.py")
    with pytest.raises(SystemExit, match="nothing was pushed"):
        kaggle_run.push(tmp_path, 60, [])


def test_every_spec_is_complete_and_has_its_own_slug() -> None:
    for name, spec in kaggle_run.KERNELS.items():
        assert {"slug", "template", "files", "prompts_as"} <= spec.keys(), name
        assert spec["template"].is_file(), name
    slugs = [spec["slug"] for spec in kaggle_run.KERNELS.values()]
    assert len(slugs) == len(set(slugs))  # two names must not push to one Kaggle kernel


def test_a_kernel_defined_in_two_files_is_refused(tmp_path: Path) -> None:
    spec = 'template = "t"\n[kernels.same]\nslug = "s"\n'
    for family in ("a", "b"):
        (tmp_path / f"{family}.toml").write_text(spec)
    with pytest.raises(SystemExit, match="defined twice"):
        kaggle_run.load_kernels(tmp_path)


def _record(monkeypatch, codes: dict[str, int] | None = None) -> list[tuple[str, ...]]:
    """Replace the shared command; return the argument lists it was given."""
    calls: list[tuple[str, ...]] = []

    def fake(*args: str) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        return _done(code=(codes or {}).get(args[0], 0))

    monkeypatch.setattr(kaggle_run, "guard", fake)
    return calls


@pytest.mark.parametrize("limit", [0, 1])
def test_the_bundle_keeps_the_prompts_bytes(tmp_path: Path, limit: int) -> None:
    prompts = tmp_path / "prompts.jsonl"
    prompts.write_bytes(b'{"a": 1}\r\n{"a": 2}\r\n')
    bundle = kaggle_run.make_bundle({}, prompts, "prompts.jsonl", limit)
    with zipfile.ZipFile(io.BytesIO(base64.b64decode(bundle))) as zf:
        kept = zf.read("prompts.jsonl")
    assert kept == (b'{"a": 1}\r\n' if limit else prompts.read_bytes())


def test_push_saves_the_ref_beside_the_bundle(tmp_path: Path, monkeypatch) -> None:
    calls = _record(monkeypatch)
    kaggle_run.push(tmp_path, 60, ["--account", "auto"])
    command, extra = calls[0][: calls[0].index("--")], calls[0][calls[0].index("--") + 1 :]
    assert command == ("push", "-p", str(tmp_path), "--ref-file", str(tmp_path / "ref.txt"))
    assert extra[:2] == ("--accelerator", "NvidiaTeslaT4")
    assert extra[-2:] == ("--account", "auto")


def _fake_adapter(tmp_path: Path, monkeypatch, exit_code: int = 0) -> list[tuple[str, ...]]:
    """A shared folder whose adapter only exits with `exit_code`; returns the guard's calls."""
    calls = _record(monkeypatch)
    (tmp_path / "kaggle_manual_adapt.py").write_text(f"raise SystemExit({exit_code})\n")
    monkeypatch.setattr(kaggle_run, "GUARD", tmp_path / "kaggle_kernel.py")
    monkeypatch.setattr(kaggle_run, "BUILD", tmp_path / "build")
    monkeypatch.setattr(kaggle_run, "owner", lambda: "first")
    return calls


def test_manual_pushes_without_an_accelerator(tmp_path: Path, monkeypatch, capsys) -> None:
    calls = _fake_adapter(tmp_path, monkeypatch)
    assert kaggle_run.manual("fair-smoke", "t1", None, 0, ["--account", "a"]) == 0
    assert len(calls) == 1
    assert calls[0][0] == "push"
    assert calls[0][calls[0].index("--") + 1 :] == ("--no-run", "--account", "a")
    out = capsys.readouterr().out
    assert "https://www.kaggle.com/code/first/book-rag-fair-serving-smoke/edit" in out
    assert "result_t1.zip" in out


def test_manual_pushes_nothing_when_the_adapter_fails(tmp_path: Path, monkeypatch) -> None:
    calls = _fake_adapter(tmp_path, monkeypatch, exit_code=1)
    assert kaggle_run.manual("fair-smoke", "t1", None, 0, []) == 1
    assert calls == []


@pytest.mark.parametrize("tag", ["", "a b", "x'y", "../up"])
def test_manual_refuses_an_unsafe_tag(tmp_path: Path, monkeypatch, tag: str) -> None:
    calls = _fake_adapter(tmp_path, monkeypatch)
    with pytest.raises(SystemExit, match="use only letters"):
        kaggle_run.manual("fair-smoke", tag, None, 0, [])
    assert calls == []


@pytest.mark.parametrize(("flags", "approved"), [([], False), (["--gpu-approved"], True)])
def test_push_forwards_gpu_approval_only_when_given(
    tmp_path: Path, monkeypatch, flags: list[str], approved: bool
) -> None:
    calls = _record(monkeypatch)
    monkeypatch.setattr("sys.argv", ["kaggle_run.py", "push", "serving", *flags])
    with pytest.raises(SystemExit):
        kaggle_run.main()
    assert ("--gpu-approved" in calls[0]) is approved


def test_a_cpu_kernel_builds_without_gpu_and_pushes_without_accelerator(
    tmp_path: Path, monkeypatch
) -> None:
    calls = _record(monkeypatch)
    cpu = {**kaggle_run.KERNELS["serving"], "gpu": False}
    monkeypatch.setattr(kaggle_run, "KERNELS", {**kaggle_run.KERNELS, "serving": cpu})
    monkeypatch.setattr(kaggle_run, "BUILD", tmp_path / "build")
    out = kaggle_run.build("serving", None, "someone")
    assert json.loads((out / "kernel-metadata.json").read_text())["enable_gpu"] is False
    monkeypatch.setattr("sys.argv", ["kaggle_run.py", "push", "serving"])
    with pytest.raises(SystemExit) as refused:
        kaggle_run.main()
    assert refused.value.code == 2 and not calls  # no estimate, no push
    monkeypatch.setattr("sys.argv", ["kaggle_run.py", "push", "serving", "--estimate-min", "60"])
    with pytest.raises(SystemExit):
        kaggle_run.main()
    assert "--accelerator" not in calls[0]
    assert calls[0][calls[0].index("--run-timeout") + 1] == "7200"
    assert "--gpu-approved" not in calls[0]


def test_later_steps_use_the_saved_ref_else_account_a(tmp_path: Path, monkeypatch) -> None:
    calls = _record(monkeypatch)
    monkeypatch.setattr(kaggle_run, "BUILD", tmp_path)
    monkeypatch.setattr(kaggle_run, "owner", lambda: "first")
    kaggle_run.follow("status", "serving")
    (tmp_path / "serving").mkdir()
    (tmp_path / "serving" / "ref.txt").write_text("second/book-rag-serving-bench\n")
    kaggle_run.follow("status", "serving", version=2)
    assert calls == [
        ("status", "first/book-rag-serving-bench"),
        ("status", "second/book-rag-serving-bench", "--version", "2"),
    ]


@pytest.mark.parametrize(("code", "steps"), [(0, ["wait", "output"]), (1, ["wait"])])
def test_wait_downloads_only_after_it_succeeds(
    tmp_path: Path, monkeypatch, code: int, steps: list[str]
) -> None:
    calls = _record(monkeypatch, {"wait": code})
    monkeypatch.setattr(kaggle_run, "BUILD", tmp_path)
    monkeypatch.setattr(kaggle_run, "owner", lambda: "first")
    assert kaggle_run.follow("wait", "serving") == code
    assert [call[0] for call in calls] == steps


def test_the_shared_command_accepts_these_arguments(tmp_path: Path, monkeypatch) -> None:
    """Parse only: no login, no network. Skipped where the shared config is absent (CI)."""
    if not kaggle_run.GUARD.is_file():
        pytest.skip(f"no shared command at {kaggle_run.GUARD}")
    spec = importlib.util.spec_from_file_location("kaggle_kernel", kaggle_run.GUARD)
    assert spec is not None
    assert spec.loader is not None
    shared = importlib.util.module_from_spec(spec)
    monkeypatch.setattr("sys.path", list(sys.path))  # the module adds its folder to the path
    spec.loader.exec_module(shared)

    calls = _record(monkeypatch)
    monkeypatch.setattr(kaggle_run, "BUILD", tmp_path)
    monkeypatch.setattr(kaggle_run, "owner", lambda: "first")
    kaggle_run.push(tmp_path, 60, ["--account", "b", "--no-wait", "--allow-active"])
    kaggle_run.push(tmp_path, 60, ["--gpu-approved"])
    kaggle_run.push(tmp_path, None, ["--account", "a"], gpu=False)
    for cmd in ("status", "wait", "output"):
        kaggle_run.follow(cmd, "serving", version=2)
        kaggle_run.follow(cmd, "serving")
    for call in calls:
        args = shared.parser().parse_args(list(call))
        if args.command == "push":
            shared.ks.parser().parse_args(["push", "-p", str(args.path), *args.extra])


def _two_cells(tmp_path: Path, monkeypatch) -> list[str]:
    monkeypatch.setattr(kaggle_run, "BUILD", tmp_path / "build")
    out = kaggle_run.build("vllm-memory", None, "someone")
    meta = json.loads((out / "kernel-metadata.json").read_text())
    assert (meta["code_file"], meta["kernel_type"]) == ("script.ipynb", "notebook")
    assert meta["enable_gpu"]  # a push would need the user's GPU approval
    notebook = json.loads((out / "script.ipynb").read_text(encoding="utf-8"))
    return ["".join(cell["source"]) for cell in notebook["cells"]]


def test_a_second_cell_stays_behind_the_pause(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.syspath_prepend(str(PATH.parents[1] / "experiments" / "shared"))
    import kaggle_steps

    first, second = _two_cells(tmp_path, monkeypatch)
    assert 'args="""--stage check"""' in first
    assert first.rstrip().endswith("kaggle_steps.pause()")
    assert 'args="""--stage run"""' in second
    assert "second_args" not in second and "__" not in second.replace('"""', "")

    ran: list[str] = []
    monkeypatch.setattr(kaggle_steps, "run", lambda b, **kw: ran.append(kw["args"]) or 0)
    now = [1000.0]
    monkeypatch.setattr(kaggle_steps.time, "time", lambda: now[0])
    monkeypatch.setattr(kaggle_steps, "_paused_at", None)
    names = {"kaggle_steps": kaggle_steps, "B": tmp_path, "sys": sys}
    # before the first cell has finished, the second one refuses with a message
    with pytest.raises(SystemExit) as early:
        exec(second, dict(names))
    assert early.value.code

    with pytest.raises(SystemExit) as pause:
        kaggle_steps.pause()
    assert pause.value.code is None  # a code or message would count as a failed cell
    now[0] += 5  # "Run All" went on to the second cell
    with pytest.raises(SystemExit) as stopped:
        exec(second, dict(names))
    assert stopped.value.code is None
    assert ran == []
    now[0] += 60  # a person started it after the review
    exec(second, dict(names))
    assert ran == ["--stage run"]


def test_one_cell_kernels_are_unchanged(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(kaggle_run, "BUILD", tmp_path / "build")
    out = kaggle_run.build("ships-smoke-2k", None, "someone")
    meta = json.loads((out / "kernel-metadata.json").read_text())
    assert (meta["code_file"], meta["kernel_type"]) == ("script.py", "script")
    assert "kaggle_steps.pause" not in (out / "script.py").read_text(encoding="utf-8")


@pytest.mark.parametrize("name", ["vllm-memory", "serving"])
def test_manual_steps_name_the_second_cell_only_when_there_is_one(
    name: str, tmp_path: Path, monkeypatch, capsys
) -> None:
    _record(monkeypatch)
    _fake_adapter(tmp_path, monkeypatch)
    monkeypatch.setattr(kaggle_run, "pushed_ref", lambda n: "someone/slug")
    assert kaggle_run.manual(name, "t1", None, 0, []) == 0
    printed = capsys.readouterr().out
    assert ("# SECOND CELL" in printed) == (name == "vllm-memory")
    assert "result_t1.zip" in printed
