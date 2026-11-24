"""Task validation: oracle passes, untouched repo fails, planted fails at target gate."""

from __future__ import annotations

import contextlib
import shutil
import stat
import tempfile
import traceback
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from harness.contracts import Gate, GateContext, GateResult, Runner, Status, Task, Verdict
from harness.gates.pipeline import build_gates, run_gates
from harness.workspace import apply_overlay, create_workspace


@dataclass(frozen=True, slots=True)
class CheckResult:
    """Outcome of one validation check (``oracle``, ``repo``, or ``planted``)."""

    name: str
    passed: bool
    reason: str
    verdict: Verdict | None = None
    infra_error: bool = False


@dataclass(frozen=True, slots=True)
class ValidationReport:
    """Result of validating one task."""

    task_id: str
    valid: bool
    checks: tuple[CheckResult, ...]
    infra_error: bool = False

    @property
    def reasons(self) -> tuple[str, ...]:
        """Failure reasons for every check that did not pass."""
        return tuple(check.reason for check in self.checks if not check.passed)


def _handle_remove_readonly(
    func: Callable[[str], object],
    path: str,
    exc: BaseException,
) -> None:
    if isinstance(exc, PermissionError):
        Path(path).chmod(stat.S_IWRITE | stat.S_IREAD)
        func(path)
        return
    raise exc


def _cleanup_dir(path: Path) -> None:
    with contextlib.suppress(OSError):
        if path.exists():
            shutil.rmtree(path, onexc=_handle_remove_readonly)


def _run_check_gates(
    task: Task,
    workspace: Path,
    runner_factory: Callable[[Path], Runner],
    gates: Sequence[Gate],
) -> Verdict:
    try:
        runner = runner_factory(workspace)
        ctx = GateContext(task=task, workspace=workspace, runner=runner)
        return run_gates(ctx, gates)
    except Exception as exc:
        return Verdict(
            results=(
                GateResult(
                    gate="runner",
                    status=Status.ERROR,
                    summary=f"{type(exc).__name__}: {exc}",
                    detail=traceback.format_exc(),
                ),
            )
        )


def _first_error(verdict: Verdict) -> GateResult:
    for res in verdict.results:
        if res.status is Status.ERROR:
            return res
    return verdict.results[-1]


def _check_oracle(
    task: Task,
    tmp_root: Path,
    runner_factory: Callable[[Path], Runner],
    gates: Sequence[Gate],
) -> CheckResult:
    if not task.oracle_dir.is_dir():
        return CheckResult(
            name="oracle",
            passed=False,
            reason=f"missing oracle directory: {task.oracle_dir}",
        )
    ws = tmp_root / "oracle"
    create_workspace(task, ws)
    apply_overlay(ws, task.oracle_dir)
    verdict = _run_check_gates(task, ws, runner_factory, gates)
    if verdict.infra_error:
        err = _first_error(verdict)
        return CheckResult(
            name="oracle",
            passed=False,
            reason=f"oracle hit infrastructure error in gate '{err.gate}': {err.summary}",
            verdict=verdict,
            infra_error=True,
        )
    if verdict.passed:
        return CheckResult(
            name="oracle",
            passed=True,
            reason="oracle passed all gates",
            verdict=verdict,
        )
    failure = verdict.first_failure
    if failure is None:
        return CheckResult(
            name="oracle",
            passed=False,
            reason="oracle did not pass (empty verdict)",
            verdict=verdict,
        )
    return CheckResult(
        name="oracle",
        passed=False,
        reason=f"oracle failed at gate '{failure.gate}': {failure.summary}",
        verdict=verdict,
    )


def _check_repo(
    task: Task,
    tmp_root: Path,
    runner_factory: Callable[[Path], Runner],
    gates: Sequence[Gate],
) -> CheckResult:
    ws = tmp_root / "repo"
    create_workspace(task, ws)
    verdict = _run_check_gates(task, ws, runner_factory, gates)
    if verdict.infra_error:
        err = _first_error(verdict)
        return CheckResult(
            name="repo",
            passed=False,
            reason=f"untouched repo hit infrastructure error in gate '{err.gate}': {err.summary}",
            verdict=verdict,
            infra_error=True,
        )
    if verdict.passed:
        return CheckResult(
            name="repo",
            passed=False,
            reason="untouched repo passed all gates (expected failure)",
            verdict=verdict,
        )
    failure = verdict.first_failure
    if failure is None:
        return CheckResult(
            name="repo",
            passed=False,
            reason="untouched repo produced an empty verdict",
            verdict=verdict,
        )
    return CheckResult(
        name="repo",
        passed=True,
        reason=f"untouched repo failed at gate '{failure.gate}'",
        verdict=verdict,
    )


def _check_planted(
    task: Task,
    tmp_root: Path,
    runner_factory: Callable[[Path], Runner],
    gates: Sequence[Gate],
) -> CheckResult:
    has_planted_dir = task.planted_dir.is_dir()
    expected_gate = task.planted_fails_at

    if expected_gate is None and not has_planted_dir:
        return CheckResult(
            name="planted",
            passed=True,
            reason="no planted solution configured",
        )
    if expected_gate is not None and not has_planted_dir:
        return CheckResult(
            name="planted",
            passed=False,
            reason=(
                f"missing planted directory: {task.planted_dir} "
                f"(planted.fails_at={expected_gate!r})"
            ),
        )
    if expected_gate is None:
        return CheckResult(
            name="planted",
            passed=False,
            reason="planted/ directory exists but planted.fails_at is not set in task.toml",
        )

    ws = tmp_root / "planted"
    create_workspace(task, ws)
    apply_overlay(ws, task.planted_dir)
    verdict = _run_check_gates(task, ws, runner_factory, gates)

    if verdict.infra_error:
        err = _first_error(verdict)
        return CheckResult(
            name="planted",
            passed=False,
            reason=f"planted hit infrastructure error in gate '{err.gate}': {err.summary}",
            verdict=verdict,
            infra_error=True,
        )
    if verdict.passed:
        return CheckResult(
            name="planted",
            passed=False,
            reason=f"planted passed all gates (expected failure at '{expected_gate}')",
            verdict=verdict,
        )

    failure = verdict.first_failure
    if failure is None:
        return CheckResult(
            name="planted",
            passed=False,
            reason="planted produced an empty verdict",
            verdict=verdict,
        )

    tests_res = next((r for r in verdict.results if r.gate == "tests"), None)
    if tests_res is None:
        if "tests" not in task.gate_order:
            reason = "planted did not run 'tests' gate ('tests' is not in gate_order)"
        else:
            reason = (
                f"planted did not reach 'tests' gate "
                f"(stopped at '{failure.gate}': {failure.summary})"
            )
        return CheckResult(
            name="planted",
            passed=False,
            reason=reason,
            verdict=verdict,
        )
    if not tests_res.passed:
        return CheckResult(
            name="planted",
            passed=False,
            reason=(
                f"planted did not pass 'tests' gate "
                f"(stopped at '{failure.gate}': {failure.summary})"
            ),
            verdict=verdict,
        )

    if failure.gate != expected_gate:
        return CheckResult(
            name="planted",
            passed=False,
            reason=f"planted failed at '{failure.gate}', expected '{expected_gate}'",
            verdict=verdict,
        )

    if not failure.counterexample or not failure.counterexample.strip():
        return CheckResult(
            name="planted",
            passed=False,
            reason=f"planted failed at '{failure.gate}' without a counterexample",
            verdict=verdict,
        )

    return CheckResult(
        name="planted",
        passed=True,
        reason=f"planted passed tests and failed at '{failure.gate}' with counterexample",
        verdict=verdict,
    )


def validate_task(
    task: Task,
    runner_factory: Callable[[Path], Runner],
) -> ValidationReport:
    """Validate ``task`` by checking oracle, untouched repo, and planted overlays."""
    try:
        gates = build_gates(task)
    except KeyError as exc:
        check = CheckResult(
            name="config",
            passed=False,
            reason=f"gate configuration error: {exc}",
            infra_error=True,
        )
        return ValidationReport(
            task_id=task.id,
            valid=False,
            checks=(check,),
            infra_error=True,
        )

    if not gates:
        check = CheckResult(
            name="config",
            passed=False,
            reason="task configures no gates",
            infra_error=True,
        )
        return ValidationReport(
            task_id=task.id,
            valid=False,
            checks=(check,),
            infra_error=True,
        )

    tmp_root = Path(tempfile.mkdtemp(prefix=f"harness-validate-{task.id}-"))
    try:
        checks = (
            _check_oracle(task, tmp_root, runner_factory, gates),
            _check_repo(task, tmp_root, runner_factory, gates),
            _check_planted(task, tmp_root, runner_factory, gates),
        )
        infra_error = any(c.infra_error for c in checks)
        valid = all(c.passed for c in checks) and not infra_error
        return ValidationReport(
            task_id=task.id,
            valid=valid,
            checks=checks,
            infra_error=infra_error,
        )
    finally:
        _cleanup_dir(tmp_root)


def discover_tasks(tasks_root: Path) -> list[Path]:
    """Return sorted task directories under ``tasks_root`` containing ``task.toml``."""
    if not tasks_root.is_dir():
        return []
    return sorted(
        entry
        for entry in tasks_root.iterdir()
        if entry.is_dir() and (entry / "task.toml").is_file()
    )
