from __future__ import annotations

import shutil
from collections.abc import Mapping, Sequence
from pathlib import Path

from harness.contracts import CommandResult, GateContext, Status
from harness.gates.typecheck import TypecheckGate
from harness.runners.local import LocalRunner
from harness.tasks import load_task
from harness.workspace import apply_overlay, create_workspace

FIXTURE_TASK = Path(__file__).parent.parent / "fixtures" / "tasks" / "01-sample"


class _ScriptedRunner:
    def __init__(self, result: CommandResult) -> None:
        self._result = result
        self.calls: list[tuple[str, ...]] = []

    def run(
        self,
        argv: Sequence[str],
        *,
        cwd: str = ".",
        timeout_s: float = 60.0,
        env: Mapping[str, str] | None = None,
    ) -> CommandResult:
        self.calls.append(tuple(argv))
        return self._result


def _setup(tmp_path: Path, *, overlay: str | None = None) -> GateContext:
    task_dir = tmp_path / "01-sample"
    shutil.copytree(FIXTURE_TASK, task_dir)
    task = load_task(task_dir)
    ws = create_workspace(task, tmp_path / "ws")
    if overlay is not None:
        apply_overlay(ws, task.root / overlay)
    return GateContext(task=task, workspace=ws, runner=LocalRunner(ws))


def test_typecheck_gate_passes_on_oracle(tmp_path: Path) -> None:
    ctx = _setup(tmp_path, overlay="oracle")
    res = TypecheckGate().run(ctx)
    assert res.status is Status.PASS
    assert res.gate == "types"


def test_typecheck_gate_fails_on_type_error(tmp_path: Path) -> None:
    ctx = _setup(tmp_path, overlay="oracle")
    (ctx.workspace / "src" / "sample" / "clamp.py").write_text(
        "def clamp(value, low, high):\n    return value\n",
        encoding="utf-8",
    )

    res = TypecheckGate().run(ctx)
    assert res.status is Status.FAIL
    assert "error:" in res.feedback
    assert "clamp.py" in res.feedback


def test_typecheck_gate_timeout_and_other_exit_are_error(tmp_path: Path) -> None:
    ctx = _setup(tmp_path)

    timeout_res = TypecheckGate(timeout_s=5.0).run(
        GateContext(
            task=ctx.task,
            workspace=ctx.workspace,
            runner=_ScriptedRunner(CommandResult(("python",), -1, "", "", 5.0, timed_out=True)),
        )
    )
    assert timeout_res.status is Status.ERROR
    assert "timed out" in timeout_res.summary

    err_res = TypecheckGate().run(
        GateContext(
            task=ctx.task,
            workspace=ctx.workspace,
            runner=_ScriptedRunner(CommandResult(("python",), 2, "", "usage error", 0.1)),
        )
    )
    assert err_res.status is Status.ERROR
    assert "code 2" in err_res.summary


def test_typecheck_gate_caps_feedback_lines_and_chars_independently(tmp_path: Path) -> None:
    ctx = _setup(tmp_path)

    # Line cap binds on its own (30 short lines < 2 000 chars total).
    many_short = "\n".join(f"src/a.py:{i}: error: bad type  [misc]" for i in range(1, 31))
    line_res = TypecheckGate().run(
        GateContext(
            task=ctx.task,
            workspace=ctx.workspace,
            runner=_ScriptedRunner(
                CommandResult(("python",), 1, f"{many_short}\nFound 30 errors\n", "", 0.1)
            ),
        )
    )
    assert line_res.status is Status.FAIL
    assert line_res.feedback
    assert len(line_res.feedback.splitlines()) == 20
    assert len(line_res.feedback) < 2_000
    assert "src/a.py:1: error:" in line_res.feedback
    assert "src/a.py:21: error:" not in line_res.feedback

    # Character cap binds on its own (5 long lines > 2 000 chars total).
    few_long = "\n".join(f"src/a.py:{i}: error: {'x' * 500}  [misc]" for i in range(1, 6))
    char_res = TypecheckGate().run(
        GateContext(
            task=ctx.task,
            workspace=ctx.workspace,
            runner=_ScriptedRunner(
                CommandResult(("python",), 1, f"{few_long}\nFound 5 errors\n", "", 0.1)
            ),
        )
    )
    assert char_res.status is Status.FAIL
    assert char_res.feedback
    assert len(char_res.feedback) == 2_000
    assert char_res.feedback.endswith("...")
    assert len(char_res.feedback.splitlines()) <= 5


def test_typecheck_gate_empty_source_paths_is_error(tmp_path: Path) -> None:
    task_dir = tmp_path / "no-src"
    (task_dir / "repo").mkdir(parents=True)
    (task_dir / "task.toml").write_text(
        'id = "no-src"\n[workspace]\nsource_paths = []\n',
        encoding="utf-8",
    )
    (task_dir / "instruction.md").write_text("x\n", encoding="utf-8")
    task = load_task(task_dir)
    ws = create_workspace(task, tmp_path / "ws")
    runner = _ScriptedRunner(CommandResult(("python",), 0, "", "", 0.0))

    res = TypecheckGate().run(GateContext(task=task, workspace=ws, runner=runner))
    assert res.status is Status.ERROR
    assert res.summary == "no source_paths configured"
    assert runner.calls == []
