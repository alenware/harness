"""Workspace creation, overlays, and temporary hidden file copies."""

from __future__ import annotations

import shutil
import stat
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

from harness.contracts import Task

HARNESS_DIR_NAME = ".harness"


def _handle_remove_readonly(
    func: Callable[[str], object],
    path: str,
    exc: BaseException,
) -> None:
    """Clear read-only attribute on Windows before retrying removal."""
    if isinstance(exc, PermissionError):
        Path(path).chmod(stat.S_IWRITE | stat.S_IREAD)
        func(path)
        return
    raise exc


def _remove_path(path: Path) -> None:
    if not path.exists() and not path.is_symlink():
        return
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path, onexc=_handle_remove_readonly)
    else:
        path.unlink(missing_ok=True)


def create_workspace(task: Task, dest: Path) -> Path:
    """Copy ``task.repo_dir`` into ``dest`` (which must not exist) and return ``dest``."""
    if dest.exists():
        raise FileExistsError(f"Workspace destination already exists: {dest}")
    if not task.repo_dir.is_dir():
        raise FileNotFoundError(f"Task repo directory does not exist: {task.repo_dir}")
    shutil.copytree(task.repo_dir, dest)
    return dest


def apply_overlay(workspace: Path, overlay: Path) -> None:
    """Copy every file of ``overlay`` over ``workspace``, creating directories as needed."""
    if not workspace.is_dir():
        raise FileNotFoundError(f"Workspace directory does not exist: {workspace}")
    if not overlay.is_dir():
        raise FileNotFoundError(f"Overlay directory does not exist: {overlay}")
    shutil.copytree(overlay, workspace, dirs_exist_ok=True)


@contextmanager
def hidden_copy(src: Path, workspace: Path, name: str) -> Iterator[Path]:
    """Copy ``src`` to ``<workspace>/.harness/<name>`` and remove it on exit."""
    if not name or "/" in name or "\\" in name or name in {".", ".."}:
        raise ValueError(f"Invalid hidden copy name: {name!r}")
    if not src.exists():
        raise FileNotFoundError(f"Hidden source does not exist: {src}")
    if not workspace.is_dir():
        raise FileNotFoundError(f"Workspace directory does not exist: {workspace}")

    harness_dir = workspace / HARNESS_DIR_NAME
    dest = harness_dir / name
    resolved_harness = harness_dir.resolve()
    resolved_dest = dest.resolve()
    if resolved_dest.parent != resolved_harness:
        raise ValueError(f"Hidden copy name escapes {HARNESS_DIR_NAME}: {name!r}")

    harness_dir.mkdir(parents=True, exist_ok=True)
    try:
        if dest.exists():
            _remove_path(dest)
        if src.is_dir():
            shutil.copytree(src, dest)
        else:
            shutil.copy2(src, dest)
        yield dest
    finally:
        _remove_path(dest)
        if harness_dir.is_dir() and not any(harness_dir.iterdir()):
            harness_dir.rmdir()
