"""Save Kaggle results into the DVC remote with the owner's private saving tool.

The tool (repository `kaggle-tools`) is cloned beside this one. Where it is absent, every call here
says so in one line and the command goes on. Where to file results: `kaggle-save.toml`.
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parent.parent


def tool_folder(root: Path = ROOT) -> Path:
    """`KAGGLE_TOOLS`, else `kaggle-tools/main` in the folder that holds this repository."""
    if env := os.environ.get("KAGGLE_TOOLS"):
        return Path(env)
    common = subprocess.run(
        ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
        cwd=root, capture_output=True, text=True, check=False,
    ).stdout.strip()  # fmt: skip
    main = Path(common).parent if common else root
    return main.parent.parent / "kaggle-tools" / "main"


def tool() -> ModuleType | None:
    path = tool_folder() / "kaggle_save.py"
    spec = importlib.util.spec_from_file_location("kaggle_save", path)
    if not path.is_file() or spec is None or spec.loader is None:
        print("Kaggle results are not saved: the private saving tool is not on this machine")
        return None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def sweep() -> None:
    """Save the hand-downloaded zips of this project that are still waiting."""
    if found := tool():
        found.sweep(ROOT)


def downloaded(folder: Path, name: str) -> None:
    """Save the output that was just downloaded into `folder`."""
    if folder.is_dir() and any(folder.iterdir()) and (found := tool()):
        found.save_quietly(folder, name, work=ROOT)
