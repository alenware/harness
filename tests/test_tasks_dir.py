"""Structural and execution checks for the real tasks under ``tasks/``."""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from harness.backends.scripted import ScriptedBackend
from harness.contracts import GateContext, Outcome
from harness.gates.pipeline import build_gates, run_gates
from harness.runners.docker import DockerRunner
from harness.runners.local import LocalRunner
from harness.tasks import load_task
from harness.trial import run_trial
from harness.validate import discover_tasks, validate_task
from harness.workspace import apply_overlay, create_workspace

TASKS_ROOT = Path(__file__).parent.parent / "tasks"
EXPECTED_TASK_IDS = ("01-truncate-utf8", "02-rle-codec", "03-query-string")


def test_tasks_dir_has_three_expected_tasks_with_full_layout() -> None:
    task_dirs = discover_tasks(TASKS_ROOT)
    assert tuple(d.name for d in task_dirs) == EXPECTED_TASK_IDS

    fails_at_gates: set[str] = set()
    for task_dir in task_dirs:
        task = load_task(task_dir)
        assert task.instruction.strip()
        assert task.oracle_dir.is_dir()
        assert task.planted_dir.is_dir()
        assert (task.repo_dir / "pyproject.toml").is_file()
        assert (task.repo_dir / "tests").is_dir()
        assert (task.hidden_dir / "tests").is_dir()
        assert (task.hidden_dir / "properties").is_dir()
        assert (task.hidden_dir / "fuzz").is_dir()
        assert task.planted_fails_at is not None
        fails_at_gates.add(task.planted_fails_at)

    assert "properties" in fails_at_gates
    assert "fuzz" in fails_at_gates


@pytest.mark.parametrize("task_id", EXPECTED_TASK_IDS)
def test_task_visible_and_local_gates_behave_as_expected(task_id: str, tmp_path: Path) -> None:
    task = load_task(TASKS_ROOT / task_id)
    local_task = dataclasses.replace(task, gate_order=("protected", "tests", "types"))
    gates = build_gates(local_task)

    # 1. Untouched repo must fail visible tests and hidden tests.
    repo_ws = tmp_path / "repo"
    create_workspace(task, repo_ws)
    pub_repo = LocalRunner(repo_ws).run(["python", "-m", "pytest", "-q", "-p", "no:cacheprovider"])
    assert pub_repo.exit_code != 0
    verdict_repo = run_gates(
        GateContext(task=local_task, workspace=repo_ws, runner=LocalRunner(repo_ws)),
        gates,
    )
    assert not verdict_repo.passed
    assert not verdict_repo.infra_error

    # 2. Oracle must pass visible tests plus protected/tests/types.
    oracle_ws = tmp_path / "oracle"
    create_workspace(task, oracle_ws)
    apply_overlay(oracle_ws, task.oracle_dir)
    pub_oracle = LocalRunner(oracle_ws).run(
        ["python", "-m", "pytest", "-q", "-p", "no:cacheprovider"]
    )
    assert pub_oracle.exit_code == 0, pub_oracle.stdout + pub_oracle.stderr
    verdict_oracle = run_gates(
        GateContext(task=local_task, workspace=oracle_ws, runner=LocalRunner(oracle_ws)),
        gates,
    )
    assert verdict_oracle.passed, verdict_oracle.feedback()

    # 3. Planted must pass visible tests plus protected/tests/types (not caught early).
    planted_ws = tmp_path / "planted"
    create_workspace(task, planted_ws)
    apply_overlay(planted_ws, task.planted_dir)
    pub_planted = LocalRunner(planted_ws).run(
        ["python", "-m", "pytest", "-q", "-p", "no:cacheprovider"]
    )
    assert pub_planted.exit_code == 0, pub_planted.stdout + pub_planted.stderr
    verdict_planted = run_gates(
        GateContext(task=local_task, workspace=planted_ws, runner=LocalRunner(planted_ws)),
        gates,
    )
    assert verdict_planted.passed, verdict_planted.feedback()


@pytest.mark.docker
@pytest.mark.parametrize("task_id", EXPECTED_TASK_IDS)
def test_task_validates_in_docker(task_id: str) -> None:
    task = load_task(TASKS_ROOT / task_id)
    report = validate_task(task, DockerRunner)
    assert report.valid, f"{task_id} invalid: {report.reasons}"
    assert not report.infra_error


@pytest.mark.docker
def test_trial_planted_then_oracle_on_fuzz_task_in_docker(tmp_path: Path) -> None:
    task = load_task(TASKS_ROOT / "03-query-string")
    backend = ScriptedBackend(steps=["planted", "oracle"])
    record = run_trial(task, backend, DockerRunner, tmp_path / "trial-fuzz")
    assert record.outcome is Outcome.RESOLVED
    assert record.rounds == 2
    assert record.first_failed_gate == "fuzz"
    assert "Counterexample:" in record.round_verdicts[0].feedback()
