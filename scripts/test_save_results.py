from pathlib import Path

import save_results


def test_without_the_tool_commands_go_on_and_say_so(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.setenv("KAGGLE_TOOLS", str(tmp_path / "absent"))
    (tmp_path / "result.txt").write_text("x")
    save_results.sweep()
    save_results.downloaded(tmp_path, "serving")
    assert capsys.readouterr().out.count("not saved") == 2


def test_an_empty_download_is_not_saved(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.setenv("KAGGLE_TOOLS", str(tmp_path / "absent"))
    save_results.downloaded(tmp_path / "missing", "serving")
    assert capsys.readouterr().out == ""
