from __future__ import annotations

import shutil
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from harness.contracts import CommandResult, GateContext, Status
from harness.gates.hidden_tests import HiddenTestsGate
from harness.runners.local import LocalRunner
from harness.tasks import load_task
from harness.workspace import apply_overlay, create_workspace

FIXTURE_TASK = Path(__file__).parent.parent / "fixtures" / "tasks" / "01-sample"


class _ScriptedRunner:
    def __init__(self, result: CommandResult | Exception) -> None:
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
        if isinstance(self._result, Exception):
            raise self._result
        return self._result


def _setup(tmp_path: Path, *, overlay: str | None = None) -> tuple[GateContext, Path]:
    task_dir = tmp_path / "01-sample"
    shutil.copytree(FIXTURE_TASK, task_dir)
    task = load_task(task_dir)
    ws = create_workspace(task, tmp_path / "ws")
    if overlay is not None:
        apply_overlay(ws, task.root / overlay)
    return GateContext(task=task, workspace=ws, runner=LocalRunner(ws)), task_dir


def test_hidden_test_source_marker_never_leaks(tmp_path: Path) -> None:
    """Marker string in a hidden test body must appear in detail only."""
    ctx, task_dir = _setup(tmp_path)
    marker = "UNIQUE_HIDDEN_SOURCE_MARKER_739184"
    secret_test = task_dir / "hidden" / "tests" / "test_marker.py"
    secret_test.write_text(
        f"from sample.clamp import clamp\n\n"
        f"def test_secret_check() -> None:\n"
        f"    assert clamp(5.0, 0.0, 1.0) == 1.0  # {marker}\n",
        encoding="utf-8",
    )

    res = HiddenTestsGate().run(ctx)

    assert res.status is Status.FAIL
    assert marker in res.detail
    assert marker not in res.summary
    assert marker not in res.feedback
    assert res.counterexample is None or marker not in res.counterexample
    assert ".harness/hidden_tests/" not in res.feedback
    assert "FAILED test_marker.py::test_secret_check" in res.feedback
    assert not (ctx.workspace / ".harness" / "hidden_tests").exists()


def test_hidden_tests_pass_on_oracle_and_cleanup(tmp_path: Path) -> None:
    ctx, _ = _setup(tmp_path, overlay="oracle")
    res = HiddenTestsGate().run(ctx)

    assert res.status is Status.PASS
    assert "passed" in res.summary
    assert not (ctx.workspace / ".harness" / "hidden_tests").exists()
    assert not (ctx.workspace / ".harness").exists()


def test_hidden_tests_fail_on_untouched_repo(tmp_path: Path) -> None:
    ctx, _ = _setup(tmp_path)
    res = HiddenTestsGate().run(ctx)

    assert res.status is Status.FAIL
    assert "FAILED test_clamp.py::" in res.feedback
    assert ".harness/hidden_tests" not in res.feedback
    assert not (ctx.workspace / ".harness" / "hidden_tests").exists()


def test_hidden_tests_cleanup_when_runner_raises(tmp_path: Path) -> None:
    ctx, _ = _setup(tmp_path)
    boom_ctx = GateContext(
        task=ctx.task,
        workspace=ctx.workspace,
        runner=_ScriptedRunner(RuntimeError("runner crashed")),
    )

    with pytest.raises(RuntimeError, match="runner crashed"):
        HiddenTestsGate().run(boom_ctx)

    assert not (ctx.workspace / ".harness" / "hidden_tests").exists()
    assert not (ctx.workspace / ".harness").exists()


def test_hidden_tests_missing_dir_is_error(tmp_path: Path) -> None:
    ctx, task_dir = _setup(tmp_path)
    shutil.rmtree(task_dir / "hidden" / "tests")

    res = HiddenTestsGate().run(ctx)
    assert res.status is Status.ERROR
    assert "missing" in res.summary


def test_hidden_tests_no_tests_collected_is_error(tmp_path: Path) -> None:
    ctx, task_dir = _setup(tmp_path)
    for test_file in (task_dir / "hidden" / "tests").glob("*.py"):
        test_file.unlink()

    res = HiddenTestsGate().run(ctx)
    assert res.status is Status.ERROR
    assert "no hidden tests collected" in res.summary


def test_hidden_tests_timeout_and_other_exit_codes_are_error(tmp_path: Path) -> None:
    ctx, _ = _setup(tmp_path)

    timeout_res = HiddenTestsGate(timeout_s=5.0).run(
        GateContext(
            task=ctx.task,
            workspace=ctx.workspace,
            runner=_ScriptedRunner(CommandResult(("python",), -1, "", "", 5.0, timed_out=True)),
        )
    )
    assert timeout_res.status is Status.ERROR
    assert "timed out" in timeout_res.summary

    err_res = HiddenTestsGate().run(
        GateContext(
            task=ctx.task,
            workspace=ctx.workspace,
            runner=_ScriptedRunner(CommandResult(("python",), 2, "", "SyntaxError", 0.1)),
        )
    )
    assert err_res.status is Status.ERROR
    assert "code 2" in err_res.summary
    assert err_res.feedback == ""


def test_hidden_tests_feedback_caps_lines_and_chars_independently(tmp_path: Path) -> None:
    ctx, _ = _setup(tmp_path)

    # Line cap binds on its own (30 short lines < 2 000 chars total).
    many_short = "\n".join(
        f"FAILED .harness/hidden_tests/test_big.py::test_{i} - bad" for i in range(30)
    )
    short_stdout = f"=== short test summary info ===\n{many_short}\n30 failed in 0.1s\n"
    line_res = HiddenTestsGate().run(
        GateContext(
            task=ctx.task,
            workspace=ctx.workspace,
            runner=_ScriptedRunner(CommandResult(("python",), 1, short_stdout, "", 0.1)),
        )
    )
    assert line_res.status is Status.FAIL
    assert line_res.feedback
    assert len(line_res.feedback.splitlines()) == 20
    assert len(line_res.feedback) < 2_000
    assert "FAILED test_big.py::test_0 - bad" in line_res.feedback
    assert "FAILED test_big.py::test_20 - bad" not in line_res.feedback
    assert ".harness/hidden_tests/" not in line_res.feedback

    # Character cap binds on its own (5 long lines > 2 000 chars total).
    few_long = "\n".join(
        f"FAILED .harness/hidden_tests/test_big.py::test_{i} - {'x' * 500}" for i in range(5)
    )
    long_stdout = f"=== short test summary info ===\n{few_long}\n5 failed in 0.1s\n"
    char_res = HiddenTestsGate().run(
        GateContext(
            task=ctx.task,
            workspace=ctx.workspace,
            runner=_ScriptedRunner(CommandResult(("python",), 1, long_stdout, "", 0.1)),
        )
    )
    assert char_res.status is Status.FAIL
    assert char_res.feedback
    assert len(char_res.feedback) == 2_000
    assert char_res.feedback.endswith("...")
    assert len(char_res.feedback.splitlines()) <= 5
    assert ".harness/hidden_tests/" not in char_res.feedback
