import subprocess
from pathlib import Path

import pytest
from docs_only import changed, docs_only


@pytest.mark.parametrize(
    ("paths", "expected"),
    [
        (["README.md"], True),
        (["docs/how-it-works/README.md", "docs/images/flow.png", "experiments/x/PREREG.md"], True),
        ([], False),  # nothing found: run everything
        (["README.md", "apps/api/src/book_rag_api/main.py"], False),
        (["docs/operations/alerts.yml"], False),
        (["docs/operations/grafana/book-rag.json"], False),
        (["packages/rag/src/book_rag/prompt.md"], False),
        ([".github/workflows/ci.yml"], False),
        (["uv.lock"], False),
    ],
)
def test_docs_only(paths: list[str], expected: bool) -> None:
    assert docs_only(paths) is expected


def test_a_code_file_renamed_or_deleted_counts_as_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def git(*args: str) -> None:
        identity = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
        subprocess.run(["git", *identity, *args], cwd=tmp_path, check=True, capture_output=True)

    git("init", "-q")
    (tmp_path / "code.py").write_text("x = 1\n" * 20)
    git("add", ".")
    git("commit", "-qm", "one")
    git("mv", "code.py", "notes.md")
    git("commit", "-qm", "two")
    monkeypatch.chdir(tmp_path)
    assert sorted(changed("HEAD^1", "HEAD")) == ["code.py", "notes.md"]
    assert docs_only(changed("HEAD^1", "HEAD")) is False
