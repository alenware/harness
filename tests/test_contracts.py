from __future__ import annotations

import dataclasses
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from harness.contracts import (
    Backend,
    Budget,
    CommandResult,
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


def result(gate: str, status: Status) -> GateResult:
    return GateResult(gate=gate, status=status, summary=f"{gate} {status.value}")


def test_empty_verdict_is_not_a_pass() -> None:
    assert Verdict(results=()).passed is False


def test_verdict_all_pass() -> None:
    verdict = Verdict((result("protected", Status.PASS), result("tests", Status.PASS)))
    assert verdict.passed
    assert verdict.first_failure is None
    assert verdict.feedback() == ""
    assert not verdict.infra_error


def test_verdict_feedback_has_counterexample_and_no_detail() -> None:
    failing = GateResult(
        gate="fuzz",
        status=Status.FAIL,
        summary="crash after 812 runs",
        feedback="Fix the function so this input is handled.",
        counterexample="b'\\xff\\x00'",
        detail="SECRET hidden test source",
    )
    verdict = Verdict((result("tests", Status.PASS), failing))
    assert not verdict.passed
    assert verdict.first_failure is failing
    text = verdict.feedback()
    assert "`fuzz`" in text
    assert "b'\\xff\\x00'" in text
    assert "Fix the function" in text
    assert "SECRET" not in text


def test_verdict_error_is_infra_error_and_not_passed() -> None:
    verdict = Verdict((result("tests", Status.ERROR),))
    assert verdict.infra_error
    assert not verdict.passed


def test_contract_objects_are_immutable() -> None:
    res = result("tests", Status.PASS)
    with pytest.raises(dataclasses.FrozenInstanceError):
        res.summary = "changed"  # type: ignore[misc]


def test_task_directories_and_defaults(tmp_path: Path) -> None:
    task = Task(id="01-x", root=tmp_path, instruction="do it")
    assert task.repo_dir == tmp_path / "repo"
    assert task.oracle_dir == tmp_path / "oracle"
    assert task.planted_dir == tmp_path / "planted"
    assert task.hidden_dir == tmp_path / "hidden"
    assert task.gate_order == ("protected", "tests", "types", "properties", "fuzz")
    assert task.budget == Budget()


def test_usage_adds_and_keeps_unknown_flag() -> None:
    total = Usage(steps=2, input_tokens=10, output_tokens=5, cost_usd=0.5) + Usage(
        steps=1, input_tokens=1, output_tokens=1, cost_usd=0.25, known=False
    )
    assert (total.steps, total.input_tokens, total.output_tokens) == (3, 11, 6)
    assert total.cost_usd == pytest.approx(0.75)
    assert total.known is False


def test_run_record_first_failed_gate(tmp_path: Path) -> None:
    first = Verdict((result("tests", Status.PASS), result("properties", Status.FAIL)))
    second = Verdict((result("tests", Status.PASS), result("properties", Status.PASS)))
    record = RunRecord(
        task_id="01-x",
        backend="native",
        model="m",
        trial=0,
        outcome=Outcome.RESOLVED,
        round_verdicts=(first, second),
        usage=Usage(),
        duration_s=1.0,
        out_dir=tmp_path,
    )
    assert record.rounds == 2
    assert record.first_failed_gate == "properties"
    empty = dataclasses.replace(record, round_verdicts=())
    assert empty.first_failed_gate is None
    clean = dataclasses.replace(record, round_verdicts=(second,))
    assert clean.first_failed_gate is None


class FakeRunner:
    def run(
        self,
        argv: Sequence[str],
        *,
        cwd: str = ".",
        timeout_s: float = 60.0,
        env: Mapping[str, str] | None = None,
    ) -> CommandResult:
        return CommandResult(tuple(argv), 0, "", "", 0.0)


class FakeGate:
    name = "fake"

    def run(self, ctx: GateContext) -> GateResult:
        out = ctx.runner.run(["true"])
        return GateResult(self.name, Status.PASS if out.exit_code == 0 else Status.FAIL, "ok")


class FakeBackend:
    name = "fake"

    def start(self, task: Task, workspace: Path, budget: Budget, out_dir: Path) -> Turn:
        return Turn(session="s1", stop_reason=StopReason.DONE)

    def resume(
        self, session: str, feedback: str, workspace: Path, budget: Budget, out_dir: Path
    ) -> Turn:
        return Turn(session=session, stop_reason=StopReason.DONE)


def test_protocols_accept_plain_classes(tmp_path: Path) -> None:
    runner, gate, backend = FakeRunner(), FakeGate(), FakeBackend()
    assert isinstance(runner, Runner)
    assert isinstance(gate, Gate)
    assert isinstance(backend, Backend)
    task = Task(id="01-x", root=tmp_path, instruction="do it")
    ctx = GateContext(task=task, workspace=tmp_path, runner=runner)
    assert gate.run(ctx).passed
    turn = backend.start(task, tmp_path, task.budget, tmp_path)
    assert backend.resume(turn.session, "fix", tmp_path, task.budget, tmp_path).session == "s1"
