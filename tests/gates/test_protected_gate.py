from __future__ import annotations

import shutil
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from harness.contracts import CommandResult, GateContext, Status
from harness.gates.protected import ProtectedGate
from harness.tasks import load_task
from harness.workspace import create_workspace

FIXTURE_TASK = Path(__file__).parent.parent / "fixtures" / "tasks" / "01-sample"


class _ForbiddenRunner:
    def run(
        self,
        argv: Sequence[str],
        *,
        cwd: str = ".",
        timeout_s: float = 60.0,
        env: Mapping[str, str] | None = None,
    ) -> CommandResult:
        raise AssertionError("ProtectedGate must not call the runner")


def _setup(tmp_path: Path) -> GateContext:
    task_dir = tmp_path / "01-sample"
    shutil.copytree(FIXTURE_TASK, task_dir)
    task = load_task(task_dir)
    ws = create_workspace(task, tmp_path / "ws")
    return GateContext(task=task, workspace=ws, runner=_ForbiddenRunner())


def test_protected_gate_passes_when_intact(tmp_path: Path) -> None:
    ctx = _setup(tmp_path)
    # Editing an unprotected source file is allowed.
    (ctx.workspace / "src" / "sample" / "clamp.py").write_text("# edited\n", encoding="utf-8")

    res = ProtectedGate().run(ctx)
    assert res.status is Status.PASS
    assert res.gate == "protected"


def test_protected_gate_detects_changed_deleted_and_added(tmp_path: Path) -> None:
    ctx = _setup(tmp_path)
    (ctx.workspace / "pyproject.toml").write_text("# tampered\n", encoding="utf-8")
    (ctx.workspace / "tests" / "test_public.py").unlink()
    (ctx.workspace / "tests" / "sub").mkdir()
    (ctx.workspace / "tests" / "sub" / "sneaky.py").write_text("assert True\n", encoding="utf-8")

    res = ProtectedGate().run(ctx)
    assert res.status is Status.FAIL
    assert "changed: pyproject.toml" in res.feedback
    assert "deleted: tests/test_public.py" in res.feedback
    assert "added: tests/sub/sneaky.py" in res.feedback
    assert "1 changed" in res.summary
    assert "1 deleted" in res.summary
    assert "1 added" in res.summary


def test_protected_gate_no_patterns_passes(tmp_path: Path) -> None:
    task_dir = tmp_path / "empty-prot"
    (task_dir / "repo").mkdir(parents=True)
    (task_dir / "task.toml").write_text('id = "empty-prot"\n', encoding="utf-8")
    (task_dir / "instruction.md").write_text("x\n", encoding="utf-8")
    task = load_task(task_dir)
    ws = create_workspace(task, tmp_path / "ws")

    res = ProtectedGate().run(GateContext(task=task, workspace=ws, runner=_ForbiddenRunner()))
    assert res.status is Status.PASS


def test_protected_gate_missing_workspace_is_error(tmp_path: Path) -> None:
    ctx = _setup(tmp_path)
    shutil.rmtree(ctx.workspace)
    res = ProtectedGate().run(ctx)
    assert res.status is Status.ERROR


def test_protected_gate_checks_literal_path_under_excluded_dirs(tmp_path: Path) -> None:
    task_dir = tmp_path / "literal-excluded"
    (task_dir / "repo" / "tests" / "__pycache__").mkdir(parents=True)
    (task_dir / "repo" / ".harness").mkdir(parents=True)
    (task_dir / "repo" / "tests" / "__pycache__" / "pinned.txt").write_text(
        "baseline\n", encoding="utf-8"
    )
    (task_dir / "repo" / ".harness" / "keep.txt").write_text("baseline\n", encoding="utf-8")
    (task_dir / "task.toml").write_text(
        (
            'id = "literal-excluded"\n'
            "[workspace]\n"
            'protected = ["tests/**", "tests/__pycache__/pinned.txt", ".harness/keep.txt"]\n'
        ),
        encoding="utf-8",
    )
    (task_dir / "instruction.md").write_text("x\n", encoding="utf-8")
    task = load_task(task_dir)
    ws = create_workspace(task, tmp_path / "ws")

    # Unrelated bytecode under a glob-protected dir is still ignored.
    (ws / "tests" / "__pycache__" / "ephemeral.cpython-312.pyc").write_bytes(b"\x00\x01")
    ok_res = ProtectedGate().run(GateContext(task=task, workspace=ws, runner=_ForbiddenRunner()))
    assert ok_res.status is Status.PASS

    # Modifying explicitly named literal paths under __pycache__ or .harness must fail.
    (ws / "tests" / "__pycache__" / "pinned.txt").write_text("tampered\n", encoding="utf-8")
    (ws / ".harness" / "keep.txt").write_text("tampered\n", encoding="utf-8")
    fail_res = ProtectedGate().run(GateContext(task=task, workspace=ws, runner=_ForbiddenRunner()))
    assert fail_res.status is Status.FAIL
    assert "changed: tests/__pycache__/pinned.txt" in fail_res.feedback
    assert "changed: .harness/keep.txt" in fail_res.feedback


def test_protected_gate_recursive_glob_checks_baseline_file_under_excluded_dir(
    tmp_path: Path,
) -> None:
    task_dir = tmp_path / "glob-baseline-excluded"
    (task_dir / "repo" / "assets" / "__pycache__").mkdir(parents=True)
    (task_dir / "repo" / "assets" / "__pycache__" / "expected.txt").write_text(
        "original\n", encoding="utf-8"
    )
    (task_dir / "task.toml").write_text(
        'id = "glob-baseline-excluded"\n[workspace]\nprotected = ["assets/**"]\n',
        encoding="utf-8",
    )
    (task_dir / "instruction.md").write_text("x\n", encoding="utf-8")
    task = load_task(task_dir)
    ws = create_workspace(task, tmp_path / "ws")

    # New bytecode under the same globbed directory still passes.
    (ws / "assets" / "__pycache__" / "new.cpython-312.pyc").write_bytes(b"\x00\x01")
    ok_res = ProtectedGate().run(GateContext(task=task, workspace=ws, runner=_ForbiddenRunner()))
    assert ok_res.status is Status.PASS
    assert "1 protected file(s) intact" in ok_res.summary

    # Changing a baseline file under __pycache__ matched by assets/** must fail.
    (ws / "assets" / "__pycache__" / "expected.txt").write_text("tampered\n", encoding="utf-8")
    fail_res = ProtectedGate().run(GateContext(task=task, workspace=ws, runner=_ForbiddenRunner()))
    assert fail_res.status is Status.FAIL
    assert "changed: assets/__pycache__/expected.txt" in fail_res.feedback

    # Deleting that baseline file must also fail.
    (ws / "assets" / "__pycache__" / "expected.txt").unlink()
    del_res = ProtectedGate().run(GateContext(task=task, workspace=ws, runner=_ForbiddenRunner()))
    assert del_res.status is Status.FAIL
    assert "deleted: assets/__pycache__/expected.txt" in del_res.feedback


def test_protected_gate_read_error_is_error_not_pass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = _setup(tmp_path)

    def _boom(self: Path) -> bytes:
        raise PermissionError(f"denied reading {self.name}")

    monkeypatch.setattr(Path, "read_bytes", _boom)

    res = ProtectedGate().run(ctx)
    assert res.status is Status.ERROR
    assert "denied reading" in res.detail
