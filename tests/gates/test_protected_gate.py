from __future__ import annotations

import shutil
from collections.abc import Mapping, Sequence
from pathlib import Path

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
