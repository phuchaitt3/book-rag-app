"""Say whether a pull request changes documentation only, so CI can skip the slow tests (#616).

Usage: python scripts/docs_only.py BASE HEAD   (stdlib only; prints "true" or "false")

Documentation is a Markdown file or a picture in docs/images. Everything else counts as code:
other files under docs/ are configuration that Compose mounts (alert rules, dashboards), and a
Markdown file inside a package may be shipped with it. When in doubt the answer is "false", which
runs everything.
"""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Sequence

CODE_DIRS = ("apps/", "packages/", "infra/", "evals/", "scripts/")


def is_doc(path: str) -> bool:
    if path.startswith("docs/images/"):
        return True
    return path.endswith(".md") and not path.startswith(CODE_DIRS)


def docs_only(paths: Sequence[str]) -> bool:
    return bool(paths) and all(is_doc(path) for path in paths)


def changed(base: str, head: str) -> list[str]:
    # Without renames, so a code file renamed to a Markdown file is listed under both names.
    out = subprocess.run(
        ["git", "diff", "--name-only", "--no-renames", "-z", base, head],
        capture_output=True,
        check=True,
    ).stdout
    return [path for path in out.decode("utf-8", "replace").split("\0") if path]


if __name__ == "__main__":
    print("true" if docs_only(changed(sys.argv[1], sys.argv[2])) else "false")
