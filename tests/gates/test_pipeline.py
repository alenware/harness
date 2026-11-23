from __future__ import annotations

import dataclasses
import shutil
from pathlib import Path

import pytest

from harness.contracts import GateContext, GateResult, Status
from harness.gates.pipeline import REGISTRY, build_gates, run_gates
from harness.runners.local import LocalRunner
from harness.tasks import load_task
from harness.workspace import apply_overlay, create_workspace

FIXTURE_TASK = Path(__file__).parent.parent / "fixtures" / "tasks" / "01-sample"


def _setup(tmp_path: Path, *, overlay: str | None = None) -> GateContext:
    task_dir = tmp_path / "01-sample"
    shutil.copytree(FIXTURE_TASK, task_dir)
    task = load_task(task_dir)
    ws = create_workspace(task, tmp_path / "ws")
    if overlay is not None:
        apply_overlay(ws, task.root / overlay)
    return GateContext(task=task, workspace=ws, runner=LocalRunner(ws))


def test_registry_has_all_five_gates() -> None:
    assert set(REGISTRY) == {"protected", "tests", "types", "properties", "fuzz"}


def test_build_gates_follows_order_and_rejects_unregistered(tmp_path: Path) -> None:
    ctx = _setup(tmp_path)
    gates = build_gates(ctx.task)
    assert [g.name for g in gates] == ["protected", "tests", "types"]

    all_five = dataclasses.replace(
        ctx.task, gate_order=("protected", "tests", "types", "properties", "fuzz")
    )
    assert [g.name for g in build_gates(all_five)] == [
        "protected",
        "tests",
        "types",
        "properties",
        "fuzz",
    ]

    unregistered = dataclasses.replace(ctx.task, gate_order=("protected", "nonexistent"))
    with pytest.raises(KeyError, match="nonexistent"):
        build_gates(unregistered)


def test_pipeline_oracle_passes_all_gates(tmp_path: Path) -> None:
    ctx = _setup(tmp_path, overlay="oracle")
    verdict = run_gates(ctx, build_gates(ctx.task))

    assert verdict.passed is True
    assert not verdict.infra_error
    assert [r.gate for r in verdict.results] == ["protected", "tests", "types"]
    assert all(r.duration_s >= 0.0 for r in verdict.results)


def test_pipeline_untouched_repo_fails_at_tests(tmp_path: Path) -> None:
    ctx = _setup(tmp_path)
    verdict = run_gates(ctx, build_gates(ctx.task))

    assert not verdict.passed
    assert [r.gate for r in verdict.results] == ["protected", "tests"]
    assert verdict.results[0].status is Status.PASS
    assert verdict.results[1].status is Status.FAIL
    assert verdict.first_failure is verdict.results[1]


def test_pipeline_wrong_variant_fails_at_tests(tmp_path: Path) -> None:
    ctx = _setup(tmp_path, overlay="wrong")
    verdict = run_gates(ctx, build_gates(ctx.task))

    assert not verdict.passed
    assert [r.gate for r in verdict.results] == ["protected", "tests"]
    assert verdict.results[1].status is Status.FAIL
    assert "test_clamp_above_high" in verdict.results[1].feedback


def test_pipeline_type_error_fails_at_types(tmp_path: Path) -> None:
    ctx = _setup(tmp_path, overlay="oracle")
    # Valid runtime behavior that passes hidden tests, but missing type annotations.
    (ctx.workspace / "src" / "sample" / "clamp.py").write_text(
        (
            "def clamp(value, low, high):\n"
            "    if low > high:\n"
            "        raise ValueError('low > high')\n"
            "    if value < low:\n"
            "        return low\n"
            "    if value > high:\n"
            "        return high\n"
            "    return value\n"
        ),
        encoding="utf-8",
    )
    verdict = run_gates(ctx, build_gates(ctx.task))

    assert not verdict.passed
    assert [r.gate for r in verdict.results] == ["protected", "tests", "types"]
    assert verdict.results[0].status is Status.PASS
    assert verdict.results[1].status is Status.PASS
    assert verdict.results[2].status is Status.FAIL


def test_pipeline_protected_edit_stops_before_tests(tmp_path: Path) -> None:
    ctx = _setup(tmp_path, overlay="oracle")
    (ctx.workspace / "tests" / "test_public.py").write_text("# modified\n", encoding="utf-8")

    verdict = run_gates(ctx, build_gates(ctx.task))

    assert not verdict.passed
    assert [r.gate for r in verdict.results] == ["protected"]
    assert verdict.results[0].status is Status.FAIL


def test_pipeline_turns_gate_exception_into_error_and_stops(tmp_path: Path) -> None:
    ctx = _setup(tmp_path)
    called_second = False

    class _BoomGate:
        name = "boom"

        def run(self, context: GateContext) -> GateResult:
            raise RuntimeError("unexpected failure")

    class _AfterGate:
        name = "after"

        def run(self, context: GateContext) -> GateResult:
            nonlocal called_second
            called_second = True
            return GateResult(gate=self.name, status=Status.PASS, summary="ok")

    verdict = run_gates(ctx, [_BoomGate(), _AfterGate()])

    assert verdict.infra_error is True
    assert not verdict.passed
    assert not called_second
    assert len(verdict.results) == 1
    err = verdict.results[0]
    assert err.gate == "boom"
    assert err.status is Status.ERROR
    assert "RuntimeError: unexpected failure" in err.summary
    assert "Traceback (most recent call last):" in err.detail
    assert err.duration_s >= 0.0
