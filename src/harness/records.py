"""Lossless JSON serialization for ``RunRecord`` and ``Verdict``."""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from harness.contracts import GateResult, Outcome, RunRecord, Status, Usage, Verdict


class RecordError(ValueError):
    """Raised when a serialized record or verdict cannot be parsed."""


def _require_mapping(value: Any, context: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise RecordError(f"{context}: expected JSON object")
    return value


def _require_str(data: Mapping[str, Any], key: str, context: str) -> str:
    if key not in data:
        raise RecordError(f"{context}: missing required key {key!r}")
    value = data[key]
    if not isinstance(value, str):
        raise RecordError(f"{context}: key {key!r} must be a string")
    return value


def _require_optional_str(data: Mapping[str, Any], key: str, context: str) -> str | None:
    if key not in data:
        return None
    value = data[key]
    if value is not None and not isinstance(value, str):
        raise RecordError(f"{context}: key {key!r} must be a string or null")
    return value


def _require_int(data: Mapping[str, Any], key: str, context: str) -> int:
    if key not in data:
        raise RecordError(f"{context}: missing required key {key!r}")
    value = data[key]
    if isinstance(value, bool) or not isinstance(value, int):
        raise RecordError(f"{context}: key {key!r} must be an integer")
    return value


def _require_float(data: Mapping[str, Any], key: str, context: str) -> float:
    if key not in data:
        raise RecordError(f"{context}: missing required key {key!r}")
    value = data[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise RecordError(f"{context}: key {key!r} must be a number")
    return float(value)


def _require_bool(data: Mapping[str, Any], key: str, context: str) -> bool:
    if key not in data:
        raise RecordError(f"{context}: missing required key {key!r}")
    value = data[key]
    if not isinstance(value, bool):
        raise RecordError(f"{context}: key {key!r} must be a boolean")
    return value


def gate_result_to_dict(result: GateResult) -> dict[str, object]:
    """Convert a ``GateResult`` into a JSON-serializable dictionary."""
    return {
        "gate": result.gate,
        "status": result.status.value,
        "summary": result.summary,
        "feedback": result.feedback,
        "counterexample": result.counterexample,
        "duration_s": result.duration_s,
        "detail": result.detail,
    }


def gate_result_from_dict(data: Any) -> GateResult:
    """Reconstruct a ``GateResult`` from a dictionary."""
    obj = _require_mapping(data, "GateResult")
    raw_status = _require_str(obj, "status", "GateResult")
    try:
        status = Status(raw_status)
    except ValueError as exc:
        raise RecordError(f"GateResult: invalid status {raw_status!r}") from exc
    return GateResult(
        gate=_require_str(obj, "gate", "GateResult"),
        status=status,
        summary=_require_str(obj, "summary", "GateResult"),
        feedback=_require_str(obj, "feedback", "GateResult") if "feedback" in obj else "",
        counterexample=_require_optional_str(obj, "counterexample", "GateResult"),
        duration_s=_require_float(obj, "duration_s", "GateResult") if "duration_s" in obj else 0.0,
        detail=_require_str(obj, "detail", "GateResult") if "detail" in obj else "",
    )


def verdict_to_dict(verdict: Verdict) -> dict[str, object]:
    """Convert a ``Verdict`` into a JSON-serializable dictionary."""
    return {
        "passed": verdict.passed,
        "infra_error": verdict.infra_error,
        "results": [gate_result_to_dict(res) for res in verdict.results],
    }


def verdict_from_dict(data: Any) -> Verdict:
    """Reconstruct a ``Verdict`` from a dictionary."""
    obj = _require_mapping(data, "Verdict")
    if "results" not in obj:
        raise RecordError("Verdict: missing required key 'results'")
    raw_results = obj["results"]
    if not isinstance(raw_results, list):
        raise RecordError("Verdict: key 'results' must be a list")
    return Verdict(results=tuple(gate_result_from_dict(item) for item in raw_results))


def usage_to_dict(usage: Usage) -> dict[str, object]:
    """Convert a ``Usage`` into a JSON-serializable dictionary."""
    return {
        "steps": usage.steps,
        "input_tokens": usage.input_tokens,
        "output_tokens": usage.output_tokens,
        "cost_usd": usage.cost_usd,
        "known": usage.known,
    }


def usage_from_dict(data: Any) -> Usage:
    """Reconstruct a ``Usage`` from a dictionary."""
    obj = _require_mapping(data, "Usage")
    return Usage(
        steps=_require_int(obj, "steps", "Usage"),
        input_tokens=_require_int(obj, "input_tokens", "Usage"),
        output_tokens=_require_int(obj, "output_tokens", "Usage"),
        cost_usd=_require_float(obj, "cost_usd", "Usage"),
        known=_require_bool(obj, "known", "Usage"),
    )


def record_to_dict(record: RunRecord, *, error: str | None = None) -> dict[str, object]:
    """Convert a ``RunRecord`` into a JSON-serializable dictionary."""
    payload: dict[str, object] = {
        "task_id": record.task_id,
        "backend": record.backend,
        "model": record.model,
        "trial": record.trial,
        "outcome": record.outcome.value,
        "round_verdicts": [verdict_to_dict(v) for v in record.round_verdicts],
        "usage": usage_to_dict(record.usage),
        "duration_s": record.duration_s,
        "out_dir": str(record.out_dir),
    }
    if error:
        payload["error"] = error
    return payload


def record_from_dict(data: Any) -> RunRecord:
    """Reconstruct a ``RunRecord`` from a dictionary."""
    obj = _require_mapping(data, "RunRecord")
    raw_outcome = _require_str(obj, "outcome", "RunRecord")
    try:
        outcome = Outcome(raw_outcome)
    except ValueError as exc:
        raise RecordError(f"RunRecord: invalid outcome {raw_outcome!r}") from exc

    if "round_verdicts" not in obj:
        raise RecordError("RunRecord: missing required key 'round_verdicts'")
    raw_verdicts = obj["round_verdicts"]
    if not isinstance(raw_verdicts, list):
        raise RecordError("RunRecord: key 'round_verdicts' must be a list")

    if "usage" not in obj:
        raise RecordError("RunRecord: missing required key 'usage'")

    return RunRecord(
        task_id=_require_str(obj, "task_id", "RunRecord"),
        backend=_require_str(obj, "backend", "RunRecord"),
        model=_require_str(obj, "model", "RunRecord"),
        trial=_require_int(obj, "trial", "RunRecord"),
        outcome=outcome,
        round_verdicts=tuple(verdict_from_dict(item) for item in raw_verdicts),
        usage=usage_from_dict(obj["usage"]),
        duration_s=_require_float(obj, "duration_s", "RunRecord"),
        out_dir=Path(_require_str(obj, "out_dir", "RunRecord")),
    )


def write_verdict(verdict: Verdict, path: Path) -> Path:
    """Write ``verdict`` as UTF-8 JSON to ``path`` and return ``path``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(verdict_to_dict(verdict), indent=2, ensure_ascii=False) + "\n"
    path.write_text(text, encoding="utf-8")
    return path


def read_verdict(path: Path) -> Verdict:
    """Read and parse a ``Verdict`` from a JSON file at ``path``."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RecordError(f"{path}: failed to read verdict JSON ({exc})") from exc
    return verdict_from_dict(raw)


def write_record(
    record: RunRecord,
    path: Path | None = None,
    *,
    error: str | None = None,
) -> Path:
    """Write ``record`` as UTF-8 JSON (defaulting to ``record.out_dir / 'record.json'``)."""
    target = path if path is not None else record.out_dir / "record.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(record_to_dict(record, error=error), indent=2, ensure_ascii=False) + "\n"
    target.write_text(text, encoding="utf-8")
    return target


def read_record(path: Path) -> RunRecord:
    """Read and parse a ``RunRecord`` from a JSON file at ``path``."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RecordError(f"{path}: failed to read record JSON ({exc})") from exc
    return record_from_dict(raw)
