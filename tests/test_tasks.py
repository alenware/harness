from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from harness.contracts import Budget
from harness.tasks import TaskError, load_task

FIXTURE_TASK = Path(__file__).parent / "fixtures" / "tasks" / "01-sample"


def _copy_fixture(tmp_path: Path, name: str = "01-sample") -> Path:
    dest = tmp_path / name
    shutil.copytree(FIXTURE_TASK, dest)
    return dest


def test_load_task_fixture(tmp_path: Path) -> None:
    task_dir = _copy_fixture(tmp_path)
    task = load_task(task_dir)

    assert task.id == "01-sample"
    assert task.root == task_dir.resolve()
    assert "clamp(value: float, low: float, high: float)" in task.instruction
    assert task.protected == ("tests/**", "pyproject.toml")
    assert task.source_paths == ("src",)
    assert task.gate_order == ("protected", "tests", "types")
    assert task.property_examples == 200
    assert task.property_seed == 0
    assert task.fuzz_runs == 200_000
    assert task.fuzz_max_seconds == 30.0
    assert task.fuzz_seed == 1
    assert task.planted_fails_at is None
    assert task.budget == Budget(
        max_steps=10, max_seconds=120.0, max_cost_usd=0.0, max_gate_rounds=2
    )


def test_load_task_defaults(tmp_path: Path) -> None:
    task_dir = tmp_path / "minimal"
    (task_dir / "repo").mkdir(parents=True)
    (task_dir / "task.toml").write_text('id = "minimal"\n', encoding="utf-8")
    (task_dir / "instruction.md").write_text("Solve it.\n", encoding="utf-8")

    task = load_task(task_dir)
    assert task.id == "minimal"
    assert task.instruction == "Solve it.\n"
    assert task.protected == ()
    assert task.source_paths == ("src",)
    assert task.gate_order == ("protected", "tests", "types", "properties", "fuzz")
    assert task.budget == Budget()


def test_load_task_full_config(tmp_path: Path) -> None:
    task_dir = tmp_path / "full-task"
    (task_dir / "repo").mkdir(parents=True)
    (task_dir / "instruction.md").write_text("Full.\n", encoding="utf-8")
    (task_dir / "task.toml").write_text(
        """
id = "full-task"
title = "Full example"

[workspace]
protected = ["tests/**"]
source_paths = ["src", "lib"]

[gates]
order = ["protected", "tests", "types", "properties", "fuzz"]

[gates.properties]
max_examples = 50
seed = 7

[gates.fuzz]
runs = 1000
max_seconds = 12.5
seed = 9

[planted]
fails_at = "fuzz"

[limits]
max_steps = 20
max_seconds = 300
max_cost_usd = 1.5
max_gate_rounds = 4
""".lstrip(),
        encoding="utf-8",
    )

    task = load_task(task_dir)
    assert task.source_paths == ("src", "lib")
    assert task.property_examples == 50
    assert task.property_seed == 7
    assert task.fuzz_runs == 1000
    assert task.fuzz_max_seconds == 12.5
    assert task.fuzz_seed == 9
    assert task.planted_fails_at == "fuzz"
    assert task.budget == Budget(
        max_steps=20, max_seconds=300.0, max_cost_usd=1.5, max_gate_rounds=4
    )


def test_load_task_missing_task_toml(tmp_path: Path) -> None:
    task_dir = _copy_fixture(tmp_path)
    (task_dir / "task.toml").unlink()
    with pytest.raises(TaskError) as exc:
        load_task(task_dir)
    assert "missing required file 'task.toml'" in str(exc.value)


def test_load_task_missing_instruction(tmp_path: Path) -> None:
    task_dir = _copy_fixture(tmp_path)
    (task_dir / "instruction.md").unlink()
    with pytest.raises(TaskError) as exc:
        load_task(task_dir)
    assert "missing required file 'instruction.md'" in str(exc.value)


def test_load_task_missing_repo(tmp_path: Path) -> None:
    task_dir = _copy_fixture(tmp_path)
    shutil.rmtree(task_dir / "repo")
    with pytest.raises(TaskError) as exc:
        load_task(task_dir)
    msg = str(exc.value)
    assert "missing required directory 'repo/'" in msg
    assert str((task_dir / "repo").resolve()) in msg


def test_load_task_invalid_toml(tmp_path: Path) -> None:
    task_dir = _copy_fixture(tmp_path)
    (task_dir / "task.toml").write_text("id = [unclosed\n", encoding="utf-8")
    with pytest.raises(TaskError) as exc:
        load_task(task_dir)
    assert "task.toml" in str(exc.value)


def test_load_task_missing_id(tmp_path: Path) -> None:
    task_dir = _copy_fixture(tmp_path)
    (task_dir / "task.toml").write_text('title = "no id"\n', encoding="utf-8")
    with pytest.raises(TaskError) as exc:
        load_task(task_dir)
    msg = str(exc.value)
    assert "task.toml" in msg
    assert "key 'id'" in msg


def test_load_task_empty_id(tmp_path: Path) -> None:
    task_dir = _copy_fixture(tmp_path)
    (task_dir / "task.toml").write_text('id = ""\n', encoding="utf-8")
    with pytest.raises(TaskError) as exc:
        load_task(task_dir)
    msg = str(exc.value)
    assert "task.toml" in msg
    assert "key 'id'" in msg


def test_load_task_id_mismatch(tmp_path: Path) -> None:
    task_dir = _copy_fixture(tmp_path, name="other-name")
    with pytest.raises(TaskError) as exc:
        load_task(task_dir)
    msg = str(exc.value)
    assert "task.toml" in msg
    assert "key 'id'" in msg


@pytest.mark.parametrize(
    ("toml_body", "expected_key"),
    [
        ("id = 123\n", "id"),
        ('id = "01-sample"\ntitle = 42\n', "title"),
        ('id = "01-sample"\nworkspace = "nope"\n', "workspace"),
        ('id = "01-sample"\n[workspace]\nprotected = "tests/**"\n', "workspace.protected"),
        ('id = "01-sample"\n[workspace]\nprotected = [1, 2]\n', "workspace.protected"),
        ('id = "01-sample"\n[workspace]\nsource_paths = 5\n', "workspace.source_paths"),
        ('id = "01-sample"\n[gates]\norder = "tests"\n', "gates.order"),
        (
            'id = "01-sample"\n[gates.properties]\nmax_examples = "many"\n',
            "gates.properties.max_examples",
        ),
        (
            'id = "01-sample"\n[gates.properties]\nmax_examples = true\n',
            "gates.properties.max_examples",
        ),
        ('id = "01-sample"\n[gates.properties]\nseed = "zero"\n', "gates.properties.seed"),
        ('id = "01-sample"\n[gates.fuzz]\nruns = "many"\n', "gates.fuzz.runs"),
        ('id = "01-sample"\n[gates.fuzz]\nruns = true\n', "gates.fuzz.runs"),
        ('id = "01-sample"\n[gates.fuzz]\nmax_seconds = true\n', "gates.fuzz.max_seconds"),
        ('id = "01-sample"\n[gates.fuzz]\nmax_seconds = "30s"\n', "gates.fuzz.max_seconds"),
        ('id = "01-sample"\n[gates.fuzz]\nseed = 1.5\n', "gates.fuzz.seed"),
        ('id = "01-sample"\n[planted]\nfails_at = 1\n', "planted.fails_at"),
        ('id = "01-sample"\n[limits]\nmax_steps = 1.5\n', "limits.max_steps"),
        ('id = "01-sample"\n[limits]\nmax_seconds = "10m"\n', "limits.max_seconds"),
        ('id = "01-sample"\n[limits]\nmax_cost_usd = "free"\n', "limits.max_cost_usd"),
        ('id = "01-sample"\n[limits]\nmax_gate_rounds = "three"\n', "limits.max_gate_rounds"),
        ('id = "01-sample"\n[limits]\nmax_gate_rounds = false\n', "limits.max_gate_rounds"),
    ],
)
def test_load_task_wrong_types(tmp_path: Path, toml_body: str, expected_key: str) -> None:
    task_dir = _copy_fixture(tmp_path)
    (task_dir / "task.toml").write_text(toml_body, encoding="utf-8")
    with pytest.raises(TaskError) as exc:
        load_task(task_dir)
    msg = str(exc.value)
    assert "task.toml" in msg
    assert f"key '{expected_key}'" in msg


def test_load_task_unknown_gate(tmp_path: Path) -> None:
    task_dir = _copy_fixture(tmp_path)
    (task_dir / "task.toml").write_text(
        'id = "01-sample"\n[gates]\norder = ["protected", "bogus"]\n',
        encoding="utf-8",
    )
    with pytest.raises(TaskError) as exc:
        load_task(task_dir)
    msg = str(exc.value)
    assert "task.toml" in msg
    assert "'gates.order'" in msg
    assert "'bogus'" in msg


def test_load_task_planted_fails_at_not_in_order(tmp_path: Path) -> None:
    task_dir = _copy_fixture(tmp_path)
    (task_dir / "task.toml").write_text(
        'id = "01-sample"\n[gates]\norder = ["protected", "tests"]\n[planted]\nfails_at = "fuzz"\n',
        encoding="utf-8",
    )
    with pytest.raises(TaskError) as exc:
        load_task(task_dir)
    msg = str(exc.value)
    assert "task.toml" in msg
    assert "key 'planted.fails_at'" in msg
    assert "'gates.order'" in msg
