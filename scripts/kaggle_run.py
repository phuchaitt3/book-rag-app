"""Build, push, wait for and fetch a Kaggle GPU kernel from files in this repository (#245).

An agent does not start GPU runs, so the usual route is `manual <name> <tag>`: it builds, adapts the
kernel with `~/claude-config/scripts/kaggle_manual_adapt.py` (no GPU, results in
`result_<tag>.zip`), pushes it as a CPU run that stops at its first cell, and prints the editor link
and the steps for the person who runs it on a GPU there.

An explicitly approved GPU run has four steps: build, push, wait, fetch. It uses the `kaggle` logins
you already have; this script never reads the credential files.

This script builds the kernel folder. Everything after that goes to the shared
`~/claude-config/scripts/kaggle_kernel.py` (#363): it pushes through the push guard, which waits
while the kernel has a queued or running version or the account has no free session, and refuses
code identical to an active version; `status` and `wait` also see older versions, which
`kaggle kernels status` does not show. Without it, nothing is pushed.

`push --account a|b|auto` (default a) picks the Kaggle account. The pushed `owner/slug` is saved
to `build/kaggle/<name>/ref.txt`, and `status`, `wait` and `output` read it from there; before
any push they use account a's.

Kernels are *generated*: a bundle of repository files (zip, base64) is embedded in a script
template, so a kernel needs no Kaggle dataset.

Each family of kernels has one spec file, `scripts/kaggle_kernels/<family>.toml`, which says what
its kernels do. At the top level it holds what they share: `template`, `prompts_as` (the name of
the `--prompts` file in the bundle) and `[files]`, where a name that ends in `/` is a folder with
all its tracked files. Each `[kernels.<name>]` table adds one kernel:
`slug` and, optionally, `vars` (more placeholders of the template; a `[vars]` table at the top level
holds the shared ones). To add a kernel, add it to its family's file or add a file; this script does
not change. New experiments use the shared template: `experiments/shared/README.md`.
A kernel with `second_args` is built as a notebook of two cells with a pause between them.

Usage (from the repository root)::

    python scripts/kaggle_run.py manual serving my-tag --prompts <prompts.jsonl>
    python scripts/kaggle_run.py build serving --prompts experiments/serving/data/prompts-208.jsonl
    # GPU push, only when the user asked for it; may wait for a session: run in background
    python scripts/kaggle_run.py push serving --gpu-approved
    python scripts/kaggle_run.py push serving --gpu-approved --account auto   # any account
    # CPU push: Kaggle stops the run at twice the estimate (at least 10 minutes more)
    python scripts/kaggle_run.py push builds-full --estimate-min 15
    python scripts/kaggle_run.py status serving
    python scripts/kaggle_run.py wait serving      # polls every 60 s, then downloads the output
    python scripts/kaggle_run.py output serving    # downloads to build/kaggle/serving-output/
    python scripts/kaggle_run.py output serving --version 2    # an older version

Results are saved into the DVC remote without a separate step: the output of `wait` and `output`,
and, on every command here, any `result_*.zip` of this project still in Downloads/kaggle-results
(`save_results.py`). The list it writes under `dvc/kaggle/` is yours to commit.

`build/` is git-ignored. The built kernel is private, GPU on (`manual` turns it off for its push;
a kernel whose spec says `gpu = false` is a CPU kernel, and `push` needs no `--gpu-approved` for
it), internet on (it downloads weights and installs vLLM). Internet in kernels needs a
phone-verified Kaggle account.
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import re
import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import save_results

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "build" / "kaggle"
GUARD = Path.home() / "claude-config" / "scripts" / "kaggle_kernel.py"
SECOND_CELL = ROOT / "experiments" / "shared" / "second_cell.py.tmpl"


def load_kernels(folder: Path) -> dict[str, dict]:
    """Kernel name -> spec, from every family file: the shared keys plus the kernel's own."""
    kernels: dict[str, dict] = {}
    for file in sorted(folder.glob("*.toml")):
        shared = tomllib.loads(file.read_text(encoding="utf-8"))
        for name, own in shared.pop("kernels").items():
            if name in kernels:
                raise SystemExit(f"kernel {name!r} is defined twice (again in {file.name})")
            spec = {**shared, **own, "vars": {**shared.get("vars", {}), **own.get("vars", {})}}
            kernels[name] = {**spec, "template": ROOT / spec["template"]}
    return kernels


KERNELS = load_kernels(ROOT / "scripts" / "kaggle_kernels")


def with_folders(files: dict[str, str]) -> dict[str, str]:
    """Replace a folder, written with a final `/`, by the files in it that git tracks."""
    out: dict[str, str] = {}
    for src, dest in files.items():
        if not src.endswith("/"):
            out[src] = dest
            continue
        listed = subprocess.run(
            ["git", "ls-files", src], cwd=ROOT, capture_output=True, text=True, check=True
        ).stdout.splitlines()
        if not listed:
            raise SystemExit(f"no tracked file in {src}")
        out |= {path: dest + path.removeprefix(src) for path in listed}
    return out


def make_bundle(
    files: dict[str, str], prompts: Path | None, prompts_as: str, limit: int = 0
) -> str:
    """Zip the named repository files (and the prompts file) and return them base64-encoded.

    `limit` keeps only the first n prompts, for a smoke kernel.
    """
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for src, dest in with_folders(files).items():
            zf.write(ROOT / src, dest)
        if prompts is not None:
            rows = prompts.read_bytes().splitlines(keepends=True)  # bytes: checksums must match
            zf.writestr(prompts_as, b"".join(rows[:limit] if limit else rows))
    return base64.b64encode(buf.getvalue()).decode()


def commit() -> str:
    out = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True)
    return out.stdout.strip() or "unknown"


def owner() -> str:
    """The logged-in Kaggle user name, from `kaggle config view` (the key is never read)."""
    out = subprocess.run(["kaggle", "config", "view"], capture_output=True, text=True, check=True)
    for line in out.stdout.splitlines():
        if line.strip().startswith("- username:"):
            return line.split(":", 1)[1].strip()
    raise SystemExit("kaggle CLI is not logged in (no username in `kaggle config view`)")


def notebook(cells: list[str]) -> dict:
    return {
        "cells": [
            {
                "cell_type": "code",
                "metadata": {"trusted": True},
                "execution_count": None,
                "outputs": [],
                "source": cell.splitlines(keepends=True),
            }
            for cell in cells
        ],
        "metadata": {
            "kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
            "language_info": {"name": "python"},
        },
        "nbformat": 4,
        "nbformat_minor": 4,
    }


def build(name: str, prompts: Path | None, user: str, limit: int = 0) -> Path:
    spec = KERNELS[name]
    out = BUILD / name
    out.mkdir(parents=True, exist_ok=True)
    script = (
        spec["template"]
        .read_text(encoding="utf-8")
        .replace("__BUNDLE__", make_bundle(spec["files"], prompts, spec["prompts_as"], limit))
        .replace("__COMMIT__", commit())
    )
    cells = [script]
    if second := spec.get("second_args"):
        cells = [
            script + "kaggle_steps.pause()\n",
            SECOND_CELL.read_text(encoding="utf-8").replace("__SECOND_ARGS__", second),
        ]
    for placeholder, value in spec.get("vars", {}).items():
        cells = [cell.replace(placeholder, value) for cell in cells]
    if left := sorted(set(re.findall(r"__[A-Z][A-Z_]*__", "".join(cells)))):
        raise SystemExit(f"kernel {name!r} gives no value for {', '.join(left)}")
    if second:
        code_file, kind = "script.ipynb", "notebook"
        (out / code_file).write_text(json.dumps(notebook(cells), indent=1), encoding="utf-8")
    else:
        code_file, kind = "script.py", "script"
        (out / code_file).write_text(cells[0], encoding="utf-8")
    meta = {
        "id": f"{user}/{spec['slug']}",
        "title": spec["slug"].replace("-", " "),  # Kaggle derives the slug from the title
        "code_file": code_file,
        "language": "python",
        "kernel_type": kind,
        "is_private": True,
        "enable_gpu": spec.get("gpu", True),
        "enable_internet": True,
        "dataset_sources": [],
        "competition_sources": [],
        "kernel_sources": [],
    }
    (out / "kernel-metadata.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return out


def guard(*args: str) -> subprocess.CompletedProcess[str]:
    """Run the shared kernel command. It finds a Python with `kagglesdk` by itself."""
    if not GUARD.is_file():
        raise SystemExit(f"push guard not found at {GUARD}; nothing was pushed or checked")
    return subprocess.run([sys.executable, str(GUARD), *args], text=True)


def cpu_limit_s(estimate_min: float) -> int:
    """Run limit of a CPU kernel, so that a run that hangs ends by itself."""
    return round(max(2 * estimate_min, estimate_min + 10) * 60)


def push(folder: Path, timeout_s: int | None, extra: list[str], gpu: bool = True) -> int:
    """Push through the guard; returns once Kaggle accepted the push or the guard gave up.

    The pushed `owner/slug` is saved in the folder: under `--account auto` it is not known before.
    `timeout_s=None` sets no run limit (`manual`: a person runs the kernel later).
    """
    command = ["push", "-p", str(folder), "--ref-file", str(folder / "ref.txt"), "--"]
    if gpu:
        command += ["--accelerator", "NvidiaTeslaT4"]
    if timeout_s is not None:
        command += ["--run-timeout", str(timeout_s)]
    return guard(*command, *extra).returncode


def manual(name: str, tag: str, prompts: Path | None, limit: int, extra: list[str]) -> int:
    """Build, adapt and save a kernel, not run, that a person then runs on a GPU in the editor."""
    if not re.fullmatch(r"[A-Za-z0-9._-]+", tag):  # it goes into notebook code and a file name
        raise SystemExit(f"tag {tag!r}: use only letters, digits, '.', '_' and '-'")
    adapter = GUARD.with_name("kaggle_manual_adapt.py")
    if not adapter.is_file():
        raise SystemExit(f"adapter not found at {adapter}; nothing was pushed")
    if prompts is None:
        print("warning: no --prompts, so the kernel holds no prompts file", file=sys.stderr)
    folder = build(name, prompts, owner(), limit)
    code = subprocess.run([sys.executable, str(adapter), str(folder), tag]).returncode
    code = code or push(folder, None, ["--no-run", *extra], gpu=False)
    if code:
        return code
    steps = [
        "Set Accelerator to GPU T4 x2.",
        "Run All. Keep the Kaggle tab in front to hear the beeps at the end.",
    ]
    if KERNELS[name].get("second_args"):
        wait = KERNELS[name].get("pause_after_min")
        steps[1:] = [
            "Run All. It stops after the first part and beeps (keep the Kaggle tab in front)."
            + (f" Expect it after about {wait} minutes." if wait else ""),
            "Copy the printed summary to the agent. Keep the page open (idle limit: 1 hour).",
            "When the agent says to go on, start the cell that begins with '# SECOND CELL' "
            "with its own play button. Keep the Kaggle tab in front to hear the beeps.",
        ]
    steps.append(f"Download result_{tag}.zip and save it in your Downloads/kaggle-results folder.")
    print(f"\nOpen https://www.kaggle.com/code/{pushed_ref(name)}/edit")
    for number, step in enumerate(steps, 1):
        print(f"{number}. {step}")
    return 0


def pushed_ref(name: str) -> str:
    """The ref of the last accepted push; account a's if this checkout has pushed none."""
    saved = BUILD / name / "ref.txt"
    if saved.is_file():
        return saved.read_text(encoding="utf-8").strip()
    return f"{owner()}/{KERNELS[name]['slug']}"


def follow(cmd: str, name: str, version: int | None = None) -> int:
    """`status`, `wait` (which then downloads) or `output` of a pushed kernel."""
    ref = pushed_ref(name)
    chosen = ["--version", str(version)] if version else []
    if cmd == "status":
        return guard("status", ref, *chosen).returncode
    if cmd == "wait":
        code = guard("wait", ref, *chosen).returncode
        if code:
            return code
    folder = BUILD / f"{name}-output"
    code = guard("output", ref, "-p", str(folder), *chosen).returncode
    if not code:
        save_results.downloaded(folder, name)
    return code


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("cmd", choices=["build", "manual", "push", "status", "wait", "output"])
    p.add_argument("kernel", choices=sorted(KERNELS))
    p.add_argument("tag", nargs="?", help="manual: name for result_<tag>.zip")
    p.add_argument("--prompts", type=Path, help="prompts file to embed (build, manual)")
    p.add_argument("--limit", type=int, default=0, help="embed only the first n prompts (smoke)")
    p.add_argument("--timeout-s", type=int, default=3 * 3600, help="GPU kernel run limit (push)")
    p.add_argument("--estimate-min", type=float, help="push, CPU kernel: expected run time")
    p.add_argument("--version", type=int, help="an older version (status, wait, output)")
    p.add_argument(
        "--no-wait", action="store_true", help="push, manual: give up instead of waiting"
    )
    p.add_argument(
        "--allow-active", action="store_true", help="push, manual: skip the guard's checks"
    )
    p.add_argument(
        "--account", choices=["a", "b", "c", "auto"], default="a", help="push, manual: which login"
    )
    p.add_argument("--gpu-approved", action="store_true", help="push: the user asked for a GPU run")
    args = p.parse_args()
    if (args.cmd == "manual") != (args.tag is not None):
        p.error("a tag is required by `manual` and accepted by no other command")

    flags = {"--no-wait": args.no_wait, "--allow-active": args.allow_active}
    extra = ["--account", args.account, *(flag for flag, on in flags.items() if on)]
    if args.cmd == "build":
        print(build(args.kernel, args.prompts, owner(), args.limit))
    elif args.cmd == "manual":
        sys.exit(manual(args.kernel, args.tag, args.prompts, args.limit, extra))
    elif args.cmd == "push":
        approval = ["--gpu-approved"] if args.gpu_approved else []
        # a kernel with `gpu = false` in its spec is a CPU run: no accelerator and no
        # `--gpu-approved` (nothing here spends the GPU quota)
        gpu = KERNELS[args.kernel].get("gpu", True)
        if not gpu and not (args.estimate_min and args.estimate_min > 0):
            p.error("a CPU kernel needs --estimate-min: Kaggle stops the run at twice that time")
        timeout_s = args.timeout_s if gpu else cpu_limit_s(args.estimate_min)
        sys.exit(push(BUILD / args.kernel, timeout_s, [*extra, *approval], gpu))
    else:
        sys.exit(follow(args.cmd, args.kernel, args.version))


if __name__ == "__main__":
    save_results.sweep()  # zips downloaded by hand since the last command
    main()
