from __future__ import annotations

import shutil
import stat
from pathlib import Path

import pytest

from harness.tasks import load_task
from harness.workspace import apply_overlay, create_workspace, hidden_copy

FIXTURE_TASK = Path(__file__).parent / "fixtures" / "tasks" / "01-sample"


def _copy_fixture(tmp_path: Path) -> Path:
    dest = tmp_path / "01-sample"
    shutil.copytree(FIXTURE_TASK, dest)
    return dest


def test_create_workspace_copies_repo(tmp_path: Path) -> None:
    task = load_task(_copy_fixture(tmp_path))
    ws = tmp_path / "ws"
    returned = create_workspace(task, ws)

    assert returned == ws
    assert (ws / "pyproject.toml").is_file()
    assert (ws / "src" / "sample" / "clamp.py").is_file()
    assert (ws / "tests" / "test_public.py").is_file()
    assert not (ws / "hidden").exists()


def test_create_workspace_fails_if_dest_exists(tmp_path: Path) -> None:
    task = load_task(_copy_fixture(tmp_path))
    ws = tmp_path / "ws"
    ws.mkdir()
    with pytest.raises(FileExistsError):
        create_workspace(task, ws)


def test_apply_overlay_overwrites_and_creates_dirs(tmp_path: Path) -> None:
    task = load_task(_copy_fixture(tmp_path))
    ws = create_workspace(task, tmp_path / "ws")

    overlay = tmp_path / "overlay"
    (overlay / "src" / "sample").mkdir(parents=True)
    (overlay / "src" / "sample" / "clamp.py").write_text("# replaced\n", encoding="utf-8")
    (overlay / "extra" / "nested").mkdir(parents=True)
    (overlay / "extra" / "nested" / "new.txt").write_text("hello\n", encoding="utf-8")

    apply_overlay(ws, overlay)

    assert (ws / "src" / "sample" / "clamp.py").read_text(encoding="utf-8") == "# replaced\n"
    assert (ws / "extra" / "nested" / "new.txt").read_text(encoding="utf-8") == "hello\n"
    assert (ws / "pyproject.toml").is_file()


def test_apply_overlay_missing_dirs(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    with pytest.raises(FileNotFoundError):
        apply_overlay(ws, tmp_path / "no-overlay")
    with pytest.raises(FileNotFoundError):
        apply_overlay(tmp_path / "no-ws", ws)


def test_hidden_copy_dir_lifecycle_and_cleanup(tmp_path: Path) -> None:
    task = load_task(_copy_fixture(tmp_path))
    ws = create_workspace(task, tmp_path / "ws")
    src = task.hidden_dir / "tests"

    with hidden_copy(src, ws, "hidden_tests") as copied:
        assert copied == ws / ".harness" / "hidden_tests"
        assert (copied / "test_clamp.py").is_file()

    assert not (ws / ".harness" / "hidden_tests").exists()
    assert not (ws / ".harness").exists()


def test_hidden_copy_cleans_up_on_exception(tmp_path: Path) -> None:
    task = load_task(_copy_fixture(tmp_path))
    ws = create_workspace(task, tmp_path / "ws")
    src = task.hidden_dir / "tests"

    with pytest.raises(RuntimeError, match="boom"), hidden_copy(src, ws, "hidden_tests") as copied:
        assert copied.is_dir()
        raise RuntimeError("boom")

    assert not (ws / ".harness" / "hidden_tests").exists()
    assert not (ws / ".harness").exists()


def test_hidden_copy_nested_and_single_file(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    single = tmp_path / "secret.py"
    single.write_text("x = 1\n", encoding="utf-8")
    folder = tmp_path / "folder"
    folder.mkdir()
    (folder / "a.txt").write_text("a\n", encoding="utf-8")

    with (
        hidden_copy(folder, ws, "dir_copy") as dir_dest,
        hidden_copy(single, ws, "file_copy.py") as file_dest,
    ):
        assert (dir_dest / "a.txt").is_file()
        assert file_dest.read_text(encoding="utf-8") == "x = 1\n"

    assert not (ws / ".harness").exists()


@pytest.mark.parametrize("bad_name", ["", ".", "..", "a/b", "a\\b"])
def test_hidden_copy_rejects_invalid_name(tmp_path: Path, bad_name: str) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    src = tmp_path / "src"
    src.mkdir()
    with pytest.raises(ValueError), hidden_copy(src, ws, bad_name):
        pass


def test_hidden_copy_missing_src_or_workspace(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    with pytest.raises(FileNotFoundError), hidden_copy(tmp_path / "missing", ws, "x"):
        pass
    src = tmp_path / "src"
    src.mkdir()
    with pytest.raises(FileNotFoundError), hidden_copy(src, tmp_path / "no-ws", "x"):
        pass


def test_hidden_copy_cleans_up_readonly_files(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    src = tmp_path / "src"
    src.mkdir()
    (src / "ro.txt").write_text("secret", encoding="utf-8")

    with hidden_copy(src, ws, "ro_copy") as copied:
        (copied / "ro.txt").chmod(stat.S_IREAD)

    assert not (ws / ".harness").exists()
