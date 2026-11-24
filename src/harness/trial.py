"""Trial loop: run a backend, judge with gates, feed back failures, repeat."""

from __future__ import annotations

import shutil
import stat
import time
import traceback
from collections.abc import Callable, Sequence
from pathlib import Path

from harness.contracts import (
    Backend,
    Budget,
    Gate,
    GateContext,
    GateResult,
    Outcome,
    Runner,
    RunRecord,
    Status,
    StopReason,
    Task,
    Turn,
    Usage,
    Verdict,
)
from harness.gates.pipeline import build_gates, run_gates
from harness.records import write_record, write_verdict
from harness.workspace import create_workspace

_LIMIT_STOP_REASONS: frozenset[StopReason] = frozenset(
    {
        StopReason.STEP_LIMIT,
        StopReason.TIME_LIMIT,
        StopReason.COST_LIMIT,
    }
)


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


def _time_remaining(budget: Budget, trial_start: float, now: float) -> float:
    """Return remaining wall-clock seconds for the trial."""
    return max(0.0, budget.max_seconds - (now - trial_start))


def _remaining_budget(
    budget: Budget,
    trial_start: float,
    usage: Usage,
    *,
    now: float,
) -> Budget | None:
    """Return the remaining budget for the next turn, or ``None`` if exhausted."""
    remaining_seconds = _time_remaining(budget, trial_start, now)
    if remaining_seconds <= 0.0:
        return None

    remaining_steps = max(0, budget.max_steps - usage.steps)
    if remaining_steps <= 0:
        return None

    remaining_cost = budget.max_cost_usd
    if budget.max_cost_usd > 0.0:
        remaining_cost = max(0.0, budget.max_cost_usd - usage.cost_usd)
        if remaining_cost <= 0.0:
            return None

    return Budget(
        max_steps=remaining_steps,
        max_seconds=remaining_seconds,
        max_cost_usd=remaining_cost,
        max_gate_rounds=budget.max_gate_rounds,
    )


def _run_gate_round(
    task: Task,
    workspace: Path,
    runner_factory: Callable[[Path], Runner],
    gates: Sequence[Gate],
) -> Verdict:
    """Run all gates for one round and return the resulting ``Verdict``."""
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


def run_trial(
    task: Task,
    backend: Backend,
    runner_factory: Callable[[Path], Runner],
    out_dir: Path,
    *,
    trial: int = 0,
    model: str = "",
    clock: Callable[[], float] = time.monotonic,
) -> RunRecord:
    """Run one full trial of ``backend`` on ``task`` and write ``record.json``."""
    budget = task.budget
    workspace = out_dir / "workspace"

    trial_start = clock()
    out_dir.mkdir(parents=True, exist_ok=True)
    gates_dir = out_dir / "gates"
    backend_out_dir = out_dir / "backend"

    round_verdicts: list[Verdict] = []
    total_usage = Usage()
    outcome = Outcome.INFRA_ERROR
    error_message: str | None = None
    record_written = False
    finalize_attempted = False

    def _finalize() -> RunRecord:
        nonlocal record_written, finalize_attempted
        finalize_attempted = True
        record = RunRecord(
            task_id=task.id,
            backend=backend.name,
            model=model,
            trial=trial,
            outcome=outcome,
            round_verdicts=tuple(round_verdicts),
            usage=total_usage,
            duration_s=max(0.0, clock() - trial_start),
            out_dir=out_dir,
        )
        write_record(record, error=error_message)
        record_written = True
        return record

    try:
        if budget.max_gate_rounds < 1:
            raise ValueError(f"budget.max_gate_rounds must be >= 1, got {budget.max_gate_rounds}")

        gates = build_gates(task)
        if not gates:
            raise ValueError(f"Task {task.id!r} configures no gates")
        _remove_path(workspace)
        _remove_path(backend_out_dir)
        create_workspace(task, workspace)
        backend_out_dir.mkdir(parents=True, exist_ok=True)

        start_budget = _remaining_budget(budget, trial_start, total_usage, now=clock())
        if start_budget is None:
            outcome = Outcome.BUDGET
            return _finalize()

        turn: Turn | None = None
        backend_error: str | None = None
        try:
            turn = backend.start(task, workspace, start_budget, backend_out_dir)
        except Exception as exc:
            backend_error = f"{type(exc).__name__}: {exc}\n{traceback.format_exc()}"
        else:
            total_usage = total_usage + turn.usage
            if turn.stop_reason is StopReason.ERROR:
                backend_error = turn.error or "backend stopped with StopReason.ERROR"

        for round_num in range(1, budget.max_gate_rounds + 1):
            verdict = _run_gate_round(task, workspace, runner_factory, gates)
            round_verdicts.append(verdict)
            write_verdict(verdict, gates_dir / f"round-{round_num}.json")

            if backend_error is not None:
                outcome = Outcome.INFRA_ERROR
                error_message = backend_error
                break

            if verdict.passed:
                outcome = Outcome.RESOLVED
                break

            if verdict.infra_error:
                outcome = Outcome.INFRA_ERROR
                first_err = next((r for r in verdict.results if r.status is Status.ERROR), None)
                error_message = (
                    f"gate {first_err.gate}: {first_err.summary}"
                    if first_err is not None
                    else "gate infrastructure error"
                )
                break

            if turn is not None and turn.stop_reason in _LIMIT_STOP_REASONS:
                outcome = Outcome.BUDGET
                break

            if _time_remaining(budget, trial_start, clock()) <= 0.0:
                outcome = Outcome.BUDGET
                break

            if round_num >= budget.max_gate_rounds:
                outcome = Outcome.FAILED
                break

            if turn is None:
                outcome = Outcome.INFRA_ERROR
                error_message = "missing session turn before resume"
                break

            feedback = verdict.feedback()
            next_budget = _remaining_budget(budget, trial_start, total_usage, now=clock())
            if next_budget is None:
                outcome = Outcome.BUDGET
                break

            try:
                turn = backend.resume(
                    turn.session, feedback, workspace, next_budget, backend_out_dir
                )
            except Exception as exc:
                turn = None
                backend_error = f"{type(exc).__name__}: {exc}\n{traceback.format_exc()}"
            else:
                total_usage = total_usage + turn.usage
                if turn.stop_reason is StopReason.ERROR:
                    backend_error = turn.error or "backend stopped with StopReason.ERROR"

        return _finalize()
    except Exception as exc:
        outcome = Outcome.INFRA_ERROR
        error_message = f"{type(exc).__name__}: {exc}\n{traceback.format_exc()}"
        _finalize()
        raise
    finally:
        if not record_written and not finalize_attempted:
            _finalize()
