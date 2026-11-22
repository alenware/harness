"""Load and validate task definitions from disk."""

from __future__ import annotations

import tomllib
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from harness.contracts import Budget, Task

KNOWN_GATES: frozenset[str] = frozenset({"protected", "tests", "types", "properties", "fuzz"})


class TaskError(ValueError):
    """Raised when a task directory or its ``task.toml`` is invalid."""


def _table(
    data: Mapping[str, Any],
    key: str,
    toml_path: Path,
    full_key: str,
) -> Mapping[str, Any]:
    if key not in data:
        return {}
    value = data[key]
    if not isinstance(value, Mapping):
        raise TaskError(f"{toml_path}: key '{full_key}' must be a table")
    return value


def _str_value(
    data: Mapping[str, Any],
    key: str,
    toml_path: Path,
    full_key: str,
) -> str | None:
    if key not in data:
        return None
    value = data[key]
    if not isinstance(value, str):
        raise TaskError(f"{toml_path}: key '{full_key}' must be a string")
    return value


def _int_value(
    data: Mapping[str, Any],
    key: str,
    toml_path: Path,
    full_key: str,
    default: int,
) -> int:
    if key not in data:
        return default
    value = data[key]
    if isinstance(value, bool) or not isinstance(value, int):
        raise TaskError(f"{toml_path}: key '{full_key}' must be an integer")
    return value


def _float_value(
    data: Mapping[str, Any],
    key: str,
    toml_path: Path,
    full_key: str,
    default: float,
) -> float:
    if key not in data:
        return default
    value = data[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TaskError(f"{toml_path}: key '{full_key}' must be a number")
    return float(value)


def _str_tuple(
    data: Mapping[str, Any],
    key: str,
    toml_path: Path,
    full_key: str,
    default: tuple[str, ...],
) -> tuple[str, ...]:
    if key not in data:
        return default
    value = data[key]
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise TaskError(f"{toml_path}: key '{full_key}' must be a list of strings")
    return tuple(value)


def load_task(path: Path) -> Task:
    """Load and validate a ``Task`` from ``path``."""
    root = path.resolve()
    toml_path = root / "task.toml"
    instruction_path = root / "instruction.md"
    repo_dir = root / "repo"

    if not toml_path.is_file():
        raise TaskError(f"{toml_path}: missing required file 'task.toml'")
    if not instruction_path.is_file():
        raise TaskError(f"{instruction_path}: missing required file 'instruction.md'")
    if not repo_dir.is_dir():
        raise TaskError(f"{repo_dir}: missing required directory 'repo/'")

    try:
        raw = tomllib.loads(toml_path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise TaskError(f"{toml_path}: invalid TOML ({exc})") from exc

    if "id" not in raw:
        raise TaskError(f"{toml_path}: missing required key 'id'")
    task_id = _str_value(raw, "id", toml_path, "id")
    if not task_id:
        raise TaskError(f"{toml_path}: key 'id' must be a non-empty string")
    if task_id != root.name:
        raise TaskError(
            f"{toml_path}: key 'id' ({task_id!r}) must match directory name ({root.name!r})"
        )

    # Optional human-readable title from the schema; validated if present.
    _str_value(raw, "title", toml_path, "title")

    default_task = Task(id=task_id, root=root, instruction="")
    default_budget = Budget()

    workspace = _table(raw, "workspace", toml_path, "workspace")
    protected = _str_tuple(
        workspace, "protected", toml_path, "workspace.protected", default_task.protected
    )
    source_paths = _str_tuple(
        workspace, "source_paths", toml_path, "workspace.source_paths", default_task.source_paths
    )

    gates = _table(raw, "gates", toml_path, "gates")
    gate_order = _str_tuple(gates, "order", toml_path, "gates.order", default_task.gate_order)
    for gate_name in gate_order:
        if gate_name not in KNOWN_GATES:
            raise TaskError(f"{toml_path}: unknown gate {gate_name!r} in 'gates.order'")

    properties = _table(gates, "properties", toml_path, "gates.properties")
    property_examples = _int_value(
        properties,
        "max_examples",
        toml_path,
        "gates.properties.max_examples",
        default_task.property_examples,
    )
    property_seed = _int_value(
        properties, "seed", toml_path, "gates.properties.seed", default_task.property_seed
    )

    fuzz = _table(gates, "fuzz", toml_path, "gates.fuzz")
    fuzz_runs = _int_value(fuzz, "runs", toml_path, "gates.fuzz.runs", default_task.fuzz_runs)
    fuzz_max_seconds = _float_value(
        fuzz, "max_seconds", toml_path, "gates.fuzz.max_seconds", default_task.fuzz_max_seconds
    )
    fuzz_seed = _int_value(fuzz, "seed", toml_path, "gates.fuzz.seed", default_task.fuzz_seed)

    planted = _table(raw, "planted", toml_path, "planted")
    planted_fails_at = _str_value(planted, "fails_at", toml_path, "planted.fails_at")
    if planted_fails_at is not None and planted_fails_at not in gate_order:
        raise TaskError(
            f"{toml_path}: key 'planted.fails_at' ({planted_fails_at!r}) is not in 'gates.order'"
        )

    limits = _table(raw, "limits", toml_path, "limits")
    budget = Budget(
        max_steps=_int_value(
            limits, "max_steps", toml_path, "limits.max_steps", default_budget.max_steps
        ),
        max_seconds=_float_value(
            limits, "max_seconds", toml_path, "limits.max_seconds", default_budget.max_seconds
        ),
        max_cost_usd=_float_value(
            limits, "max_cost_usd", toml_path, "limits.max_cost_usd", default_budget.max_cost_usd
        ),
        max_gate_rounds=_int_value(
            limits,
            "max_gate_rounds",
            toml_path,
            "limits.max_gate_rounds",
            default_budget.max_gate_rounds,
        ),
    )

    instruction = instruction_path.read_text(encoding="utf-8")
    return Task(
        id=task_id,
        root=root,
        instruction=instruction,
        protected=protected,
        source_paths=source_paths,
        gate_order=gate_order,
        property_examples=property_examples,
        property_seed=property_seed,
        fuzz_runs=fuzz_runs,
        fuzz_max_seconds=fuzz_max_seconds,
        fuzz_seed=fuzz_seed,
        planted_fails_at=planted_fails_at,
        budget=budget,
    )
