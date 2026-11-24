"""Trial loop: run a backend, judge with gates, feed back failures, repeat."""

from __future__ import annotations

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


def _remaining_budget(budget: Budget, trial_start: float, usage: Usage) -> Budget | None:
    """Return the remaining budget for the next turn, or ``None`` if exhausted."""
    elapsed = time.monotonic() - trial_start
    remaining_seconds = max(0.0, budget.max_seconds - elapsed)
    if budget.max_seconds > 0.0 and remaining_seconds <= 0.0:
        return None

    remaining_steps = budget.max_steps
    if budget.max_steps > 0:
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
    gates_dir: Path,
    round_num: int,
) -> Verdict:
    """Run all gates for one round and persist ``gates/round-<r>.json``."""
    try:
        runner = runner_factory(workspace)
        ctx = GateContext(task=task, workspace=workspace, runner=runner)
        verdict = run_gates(ctx, gates)
    except Exception as exc:
        verdict = Verdict(
            results=(
                GateResult(
                    gate="runner",
                    status=Status.ERROR,
                    summary=f"{type(exc).__name__}: {exc}",
                    detail=traceback.format_exc(),
                ),
            )
        )
    write_verdict(verdict, gates_dir / f"round-{round_num}.json")
    return verdict


def run_trial(
    task: Task,
    backend: Backend,
    runner_factory: Callable[[Path], Runner],
    out_dir: Path,
    *,
    trial: int = 0,
    model: str = "",
) -> RunRecord:
    """Run one full trial of ``backend`` on ``task`` and write ``record.json``."""
    budget = task.budget
    if budget.max_gate_rounds < 1:
        raise ValueError(f"budget.max_gate_rounds must be >= 1, got {budget.max_gate_rounds}")

    workspace = out_dir / "workspace"
    if workspace.exists():
        raise FileExistsError(f"Workspace destination already exists: {workspace}")

    trial_start = time.monotonic()
    out_dir.mkdir(parents=True, exist_ok=True)
    gates_dir = out_dir / "gates"

    round_verdicts: list[Verdict] = []
    total_usage = Usage()
    outcome = Outcome.INFRA_ERROR
    error_message: str | None = None
    record_written = False

    def _finalize() -> RunRecord:
        nonlocal record_written
        record = RunRecord(
            task_id=task.id,
            backend=backend.name,
            model=model,
            trial=trial,
            outcome=outcome,
            round_verdicts=tuple(round_verdicts),
            usage=total_usage,
            duration_s=time.monotonic() - trial_start,
            out_dir=out_dir,
        )
        write_record(record, error=error_message)
        record_written = True
        return record

    try:
        gates = build_gates(task)
        if not gates:
            raise ValueError(f"Task {task.id!r} configures no gates")
        create_workspace(task, workspace)

        start_budget = Budget(
            max_steps=budget.max_steps,
            max_seconds=max(0.0, budget.max_seconds - (time.monotonic() - trial_start)),
            max_cost_usd=budget.max_cost_usd,
            max_gate_rounds=budget.max_gate_rounds,
        )

        turn: Turn | None = None
        backend_error: str | None = None
        try:
            turn = backend.start(task, workspace, start_budget, out_dir)
        except Exception as exc:
            backend_error = f"{type(exc).__name__}: {exc}\n{traceback.format_exc()}"
        else:
            total_usage = total_usage + turn.usage
            if turn.stop_reason is StopReason.ERROR:
                backend_error = turn.error or "backend stopped with StopReason.ERROR"

        for round_num in range(1, budget.max_gate_rounds + 1):
            verdict = _run_gate_round(task, workspace, runner_factory, gates, gates_dir, round_num)
            round_verdicts.append(verdict)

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

            if round_num >= budget.max_gate_rounds:
                outcome = Outcome.FAILED
                break

            next_budget = _remaining_budget(budget, trial_start, total_usage)
            if next_budget is None:
                outcome = Outcome.BUDGET
                break

            if turn is None:
                outcome = Outcome.INFRA_ERROR
                error_message = "missing session turn before resume"
                break
            feedback = verdict.feedback()
            try:
                turn = backend.resume(turn.session, feedback, workspace, next_budget, out_dir)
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
        if not record_written:
            _finalize()
