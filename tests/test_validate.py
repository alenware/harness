"""Tests for task validation and `harness tasks` CLI using broken copies under tmp_path."""

from __future__ import annotations

import dataclasses
import shutil
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from harness.cli import EXIT_ERROR, EXIT_FAILED, EXIT_OK, main
from harness.contracts import CommandResult, Runner, Task
from harness.runners.local import LocalRunner
from harness.tasks import load_task
from harness.validate import discover_tasks, validate_task

FIXTURE_01 = Path(__file__).parent / "fixtures" / "tasks" / "01-sample"
FIXTURE_02 = Path(__file__).parent / "fixtures" / "tasks" / "02-truncate"


class _LocalPropertiesRunner:
    """Real LocalRunner for tests/types; evaluates truncate property without host Hypothesis."""

    def __init__(self, workspace: Path) -> None:
        self._local = LocalRunner(workspace)

    def run(
        self,
        argv: Sequence[str],
        *,
        cwd: str = ".",
        timeout_s: float = 60.0,
        env: Mapping[str, str] | None = None,
    ) -> CommandResult:
        if any("hidden_properties" in part for part in argv):
            probe = (
                "import sys; sys.path.insert(0, 'src'); "
                "from truncate_pkg import truncate; "
                "cases = [('ééééé', 9), ('hello', 3), ('', 5), ('🎉🎊🎈', 5)]; "
                "bad = [(t, m, truncate(t, m)) for t, m in cases "
                "if not t.startswith(truncate(t, m)) "
                "or len(truncate(t, m).encode('utf-8')) > max(0, m)]; "
                "sys.exit(0 if not bad else 1)"
            )
            res = self._local.run(["python", "-c", probe], cwd=cwd, timeout_s=timeout_s, env=env)
            if res.exit_code == 0:
                return CommandResult(
                    argv=tuple(argv),
                    exit_code=0,
                    stdout="3 passed in 0.05s\n",
                    stderr="",
                    duration_s=res.duration_s,
                )
            stdout = (
                "=================================== FAILURES ===================================\n"
                "_______________________________ test_fits_budget _______________________________\n"
                "E   AssertionError: encoded length 10 exceeds budget 9\n"
                "E   Failing test case: test_fits_budget(\n"
                "E       text='ééééé',\n"
                "E       max_bytes=9,\n"
                "E   )\n"
                "=========================== short test summary info ============================\n"
                "FAILED .harness/hidden_properties/test_props.py::test_fits_budget - Assertion\n"
                "1 failed, 2 passed in 0.05s\n"
            )
            return CommandResult(
                argv=tuple(argv),
                exit_code=1,
                stdout=stdout,
                stderr="",
                duration_s=res.duration_s,
            )
        return self._local.run(argv, cwd=cwd, timeout_s=timeout_s, env=env)


def _copy_fixture_local(tmp_path: Path, name: str = "02-truncate") -> Path:
    """Copy 02-truncate into tmp_path and trim gate_order to local-runnable gates."""
    dest = tmp_path / name
    shutil.copytree(FIXTURE_02, dest)
    toml_path = dest / "task.toml"
    text = toml_path.read_text(encoding="utf-8")
    text = text.replace(
        'order = ["protected", "tests", "types", "properties", "fuzz"]',
        'order = ["protected", "tests", "types", "properties"]',
    )
    if name != "02-truncate":
        text = text.replace('id = "02-truncate"', f'id = "{name}"')
    toml_path.write_text(text, encoding="utf-8")
    return dest


def test_validate_valid_fixture_task(tmp_path: Path) -> None:
    task_dir = _copy_fixture_local(tmp_path)
    task = load_task(task_dir)

    report = validate_task(task, _LocalPropertiesRunner)

    assert report.valid is True
    assert report.infra_error is False
    assert report.reasons == ()
    assert [c.name for c in report.checks] == ["oracle", "repo", "planted"]
    assert all(c.passed for c in report.checks)


def test_validate_rejects_oracle_that_fails(tmp_path: Path) -> None:
    task_dir = _copy_fixture_local(tmp_path)
    oracle_file = task_dir / "oracle" / "src" / "truncate_pkg" / "truncate.py"
    oracle_file.write_text(
        "from __future__ import annotations\n\n"
        "def truncate(text: str, max_bytes: int) -> str:\n"
        '    return ""\n',
        encoding="utf-8",
    )
    task = load_task(task_dir)

    report = validate_task(task, _LocalPropertiesRunner)

    assert report.valid is False
    assert report.infra_error is False
    oracle_check = next(c for c in report.checks if c.name == "oracle")
    assert oracle_check.passed is False
    assert "oracle failed" in oracle_check.reason


def test_validate_rejects_repo_that_passes(tmp_path: Path) -> None:
    task_dir = _copy_fixture_local(tmp_path)
    shutil.copy2(
        task_dir / "oracle" / "src" / "truncate_pkg" / "truncate.py",
        task_dir / "repo" / "src" / "truncate_pkg" / "truncate.py",
    )
    task = load_task(task_dir)

    report = validate_task(task, _LocalPropertiesRunner)

    assert report.valid is False
    assert report.infra_error is False
    repo_check = next(c for c in report.checks if c.name == "repo")
    assert repo_check.passed is False
    assert "passed all gates" in repo_check.reason


def test_validate_rejects_planted_caught_by_tests(tmp_path: Path) -> None:
    task_dir = _copy_fixture_local(tmp_path)
    planted_file = task_dir / "planted" / "src" / "truncate_pkg" / "truncate.py"
    planted_file.write_text(
        "from __future__ import annotations\n\n"
        "def truncate(text: str, max_bytes: int) -> str:\n"
        '    return "wrong"\n',
        encoding="utf-8",
    )
    task = load_task(task_dir)

    report = validate_task(task, _LocalPropertiesRunner)

    assert report.valid is False
    assert report.infra_error is False
    planted_check = next(c for c in report.checks if c.name == "planted")
    assert planted_check.passed is False
    assert "tests" in planted_check.reason


def test_validate_rejects_planted_that_passes_everything(tmp_path: Path) -> None:
    task_dir = _copy_fixture_local(tmp_path)
    shutil.copy2(
        task_dir / "oracle" / "src" / "truncate_pkg" / "truncate.py",
        task_dir / "planted" / "src" / "truncate_pkg" / "truncate.py",
    )
    task = load_task(task_dir)

    report = validate_task(task, _LocalPropertiesRunner)

    assert report.valid is False
    assert report.infra_error is False
    planted_check = next(c for c in report.checks if c.name == "planted")
    assert planted_check.passed is False
    assert "passed all gates" in planted_check.reason


def test_validate_rejects_planted_wrong_gate_and_missing_counterexample(tmp_path: Path) -> None:
    task_dir = _copy_fixture_local(tmp_path)
    planted_file = task_dir / "planted" / "src" / "truncate_pkg" / "truncate.py"
    # Passes hidden tests, fails mypy --strict (`types`), which has no counterexample.
    planted_file.write_text(
        "def truncate(text, max_bytes):\n"
        "    if max_bytes <= 0:\n"
        '        return ""\n'
        '    return text.encode("utf-8")[:max_bytes].decode("utf-8", errors="ignore")\n',
        encoding="utf-8",
    )
    task = load_task(task_dir)

    report = validate_task(task, _LocalPropertiesRunner)
    assert report.valid is False
    planted_check = next(c for c in report.checks if c.name == "planted")
    assert planted_check.passed is False
    assert "expected 'properties'" in planted_check.reason

    # Even if planted.fails_at is set to "types", types produces no counterexample so it fails.
    task_expect_types = dataclasses.replace(task, planted_fails_at="types")
    report_types = validate_task(task_expect_types, _LocalPropertiesRunner)
    assert report_types.valid is False
    planted_types = next(c for c in report_types.checks if c.name == "planted")
    assert "without a counterexample" in planted_types.reason


def test_validate_missing_planted_dir_rules(tmp_path: Path) -> None:
    task_dir = _copy_fixture_local(tmp_path)
    shutil.rmtree(task_dir / "planted")
    task = load_task(task_dir)

    # With planted.fails_at still set, missing planted/ fails validation.
    report_missing = validate_task(task, _LocalPropertiesRunner)
    assert report_missing.valid is False
    planted_missing = next(c for c in report_missing.checks if c.name == "planted")
    assert "missing planted directory" in planted_missing.reason

    # With planted.fails_at absent and no planted/ directory, validation succeeds.
    task_no_planted = dataclasses.replace(task, planted_fails_at=None)
    report_ok = validate_task(task_no_planted, _LocalPropertiesRunner)
    assert report_ok.valid is True


def test_validate_status_error_marks_invalid_with_infra_error(tmp_path: Path) -> None:
    task_dir = _copy_fixture_local(tmp_path)
    task = load_task(task_dir)

    class ErrorRunner:
        def run(
            self,
            argv: Sequence[str],
            *,
            cwd: str = ".",
            timeout_s: float = 60.0,
            env: Mapping[str, str] | None = None,
        ) -> CommandResult:
            del argv, cwd, timeout_s, env
            return CommandResult(
                argv=("python",),
                exit_code=-1,
                stdout="",
                stderr="timed out",
                duration_s=0.1,
                timed_out=True,
            )

    def _factory(_ws: Path) -> Runner:
        return ErrorRunner()

    report = validate_task(task, _factory)
    assert report.valid is False
    assert report.infra_error is True
    assert any("infrastructure error" in reason for reason in report.reasons)


def test_validate_empty_gate_order_is_infra_error(tmp_path: Path) -> None:
    task_dir = _copy_fixture_local(tmp_path)
    task: Task = dataclasses.replace(load_task(task_dir), gate_order=())

    report = validate_task(task, LocalRunner)
    assert report.valid is False
    assert report.infra_error is True


def test_validate_rejects_planted_when_tests_not_in_gate_order(tmp_path: Path) -> None:
    task_dir = _copy_fixture_local(tmp_path)
    task: Task = dataclasses.replace(
        load_task(task_dir),
        gate_order=("protected", "types", "properties"),
        planted_fails_at="properties",
    )

    report = validate_task(task, _LocalPropertiesRunner)
    assert report.valid is False
    assert report.infra_error is False
    planted_check = next(c for c in report.checks if c.name == "planted")
    assert planted_check.passed is False
    assert "tests" in planted_check.reason


def test_cli_tasks_validate_catches_infra_exception_as_single_line_stderr_exit_2(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import tempfile

    sample_copy = tmp_path / "01-sample"
    shutil.copytree(FIXTURE_01, sample_copy)

    def _deny_mkdtemp(*_args: object, **_kwargs: object) -> str:
        raise PermissionError("temp dir denied")

    monkeypatch.setattr(tempfile, "mkdtemp", _deny_mkdtemp)
    code = main(["tasks", "validate", str(sample_copy), "--runner", "local"])
    assert code == EXIT_ERROR
    err_lines = [line for line in capsys.readouterr().err.splitlines() if line.strip()]
    assert len(err_lines) == 1
    assert "PermissionError" in err_lines[0]
    assert "temp dir denied" in err_lines[0]


def test_discover_tasks(tmp_path: Path) -> None:
    _copy_fixture_local(tmp_path, "02-second")
    _copy_fixture_local(tmp_path, "01-first")
    (tmp_path / "not-a-task").mkdir()

    found = discover_tasks(tmp_path)
    assert [p.name for p in found] == ["01-first", "02-second"]
    assert discover_tasks(tmp_path / "missing") == []


# ------------------------------------------------------------ harness tasks CLI


def test_cli_tasks_list_and_validate(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    tasks_root = tmp_path / "tasks"
    tasks_root.mkdir()
    sample_copy = tasks_root / "01-sample"
    shutil.copytree(FIXTURE_01, sample_copy)

    assert main(["tasks", "list", "--tasks-dir", str(tasks_root)]) == EXIT_OK
    list_out = capsys.readouterr().out
    assert "01-sample" in list_out

    assert main(["tasks", "validate", str(sample_copy), "--runner", "local"]) == EXIT_OK
    val_out = capsys.readouterr().out
    assert "VALID 01-sample" in val_out

    assert (
        main(["tasks", "validate", "--all", "--tasks-dir", str(tasks_root), "--runner", "local"])
        == EXIT_OK
    )
    assert "VALID 01-sample" in capsys.readouterr().out

    # Break oracle -> exit 1 (invalid)
    (sample_copy / "oracle" / "src" / "sample" / "clamp.py").write_text(
        "def clamp(value: float, low: float, high: float) -> float:\n    return 0.0\n",
        encoding="utf-8",
    )
    assert main(["tasks", "validate", str(sample_copy), "--runner", "local"]) == EXIT_FAILED
    assert "INVALID 01-sample" in capsys.readouterr().out

    # Usage errors -> exit 2
    assert main(["tasks", "validate"]) == EXIT_ERROR
    assert main(["tasks", "validate", str(sample_copy), "--all"]) == EXIT_ERROR
    assert main(["tasks", "list", "--tasks-dir", str(tmp_path / "missing")]) == EXIT_ERROR
    assert main(["tasks"]) == EXIT_ERROR


def test_cli_tasks_list_catches_invalid_utf8_instruction_as_single_line_stderr_exit_2(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    tasks_root = tmp_path / "tasks"
    tasks_root.mkdir()
    sample_copy = tasks_root / "01-sample"
    shutil.copytree(FIXTURE_01, sample_copy)
    (sample_copy / "instruction.md").write_bytes(b"invalid utf-8 byte: \xff\n")

    code = main(["tasks", "list", "--tasks-dir", str(tasks_root)])
    assert code == EXIT_ERROR
    err_lines = [line for line in capsys.readouterr().err.splitlines() if line.strip()]
    assert len(err_lines) == 1
    assert "UnicodeDecodeError" in err_lines[0]
