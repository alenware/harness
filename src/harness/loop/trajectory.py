"""Append-only JSONL trajectory writer and session reloader."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from harness.contracts import Budget
from harness.loop.client import ToolCall

TRAJECTORY_FILENAME = "trajectory.jsonl"


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _budget_to_dict(budget: Budget) -> dict[str, int | float]:
    return {
        "max_steps": budget.max_steps,
        "max_seconds": budget.max_seconds,
        "max_cost_usd": budget.max_cost_usd,
        "max_gate_rounds": budget.max_gate_rounds,
    }


def _budget_from_dict(raw: Mapping[str, Any]) -> Budget:
    return Budget(
        max_steps=int(raw.get("max_steps", 40)),
        max_seconds=float(raw.get("max_seconds", 600.0)),
        max_cost_usd=float(raw.get("max_cost_usd", 0.0)),
        max_gate_rounds=int(raw.get("max_gate_rounds", 3)),
    )


@dataclass(frozen=True, slots=True)
class ToolResultRecord:
    """One tool execution result logged in a trajectory step."""

    tool_call_id: str
    name: str
    content: str


@dataclass(slots=True)
class ReloadedSession:
    """Conversation state reconstructed from a ``trajectory.jsonl`` file."""

    session: str
    task_id: str
    model: str
    protected: tuple[str, ...]
    initial_budget: Budget
    messages: list[dict[str, Any]]
    used_steps: int
    used_cost_usd: float
    used_duration_s: float
    next_turn_index: int


class TrajectoryWriter:
    """Writes and flushes ``trajectory.jsonl`` line-by-line after every event."""

    def __init__(self, path: Path) -> None:
        self._path = path

    @property
    def path(self) -> Path:
        return self._path

    def _write_line(self, record: Mapping[str, Any], *, mode: str = "a") -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        serialized = json.dumps(record, ensure_ascii=False)
        with self._path.open(mode, encoding="utf-8", newline="\n") as fh:
            fh.write(serialized + "\n")
            fh.flush()

    def write_header(
        self,
        *,
        session: str,
        task_id: str,
        model: str,
        limits: Budget,
        pricing_configured: bool,
        cost_limit_applied: bool,
        protected: Sequence[str],
        initial_messages: Sequence[Mapping[str, Any]],
    ) -> None:
        """Create ``trajectory.jsonl`` with its first header line and flush."""
        cost_note = (
            "pricing configured; cost limit applied when max_cost_usd > 0"
            if pricing_configured
            else "prices not configured; cost reported as 0 and cost limit not applied"
        )
        self._write_line(
            {
                "type": "header",
                "session": session,
                "task_id": task_id,
                "model": model,
                "limits": _budget_to_dict(limits),
                "pricing_configured": pricing_configured,
                "cost_limit_applied": cost_limit_applied,
                "cost_note": cost_note,
                "protected": list(protected),
                "initial_messages": [dict(m) for m in initial_messages],
                "started_at": _utc_now_iso(),
            },
            mode="w",
        )

    def write_resume(
        self,
        *,
        session: str,
        turn: int,
        feedback: str,
        limits: Budget,
    ) -> None:
        """Append a resume event recording feedback sent to the model."""
        self._write_line(
            {
                "type": "resume",
                "session": session,
                "turn": turn,
                "feedback": feedback,
                "limits": _budget_to_dict(limits),
                "timestamp": _utc_now_iso(),
            }
        )

    def write_step(
        self,
        *,
        session: str,
        turn: int,
        step: int,
        response_text: str,
        finish_reason: str,
        tool_calls: Sequence[ToolCall],
        tool_results: Sequence[ToolResultRecord],
        input_tokens: int,
        output_tokens: int,
        cost_usd: float,
        duration_s: float,
    ) -> None:
        """Append one completed step (response, tool calls, tool results, tokens, timing)."""
        self._write_line(
            {
                "type": "step",
                "session": session,
                "turn": turn,
                "step": step,
                "response": {
                    "text": response_text,
                    "finish_reason": finish_reason,
                },
                "tool_calls": [
                    {"id": tc.id, "name": tc.name, "arguments": tc.arguments} for tc in tool_calls
                ],
                "tool_results": [
                    {
                        "tool_call_id": tr.tool_call_id,
                        "name": tr.name,
                        "content": tr.content,
                    }
                    for tr in tool_results
                ],
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "cost_usd": cost_usd,
                "duration_s": duration_s,
                "timestamp": _utc_now_iso(),
            }
        )

    def write_error(
        self,
        *,
        session: str,
        turn: int,
        step: int,
        error: str,
        duration_s: float,
    ) -> None:
        """Append a provider or backend error event."""
        self._write_line(
            {
                "type": "error",
                "session": session,
                "turn": turn,
                "step": step,
                "error": error,
                "duration_s": duration_s,
                "timestamp": _utc_now_iso(),
            }
        )


def load_trajectory(path: Path) -> list[dict[str, Any]]:
    """Read and JSON-parse every line of ``trajectory.jsonl``."""
    entries: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as fh:
        for raw_line in fh:
            line = raw_line.strip()
            if not line:
                continue
            parsed = json.loads(line)
            if not isinstance(parsed, dict):
                raise ValueError(f"Trajectory line in {path} must be a JSON object")
            entries.append(parsed)
    return entries


def reload_session_from_trajectory(path: Path, session: str) -> ReloadedSession | None:
    """Reload conversation history and usage for ``session`` from ``path``, or return ``None``."""
    if not path.is_file():
        return None
    try:
        entries = load_trajectory(path)
    except (OSError, ValueError, json.JSONDecodeError):
        return None
    if not entries:
        return None

    header = entries[0]
    if header.get("type") != "header" or header.get("session") != session:
        return None

    raw_initial = header.get("initial_messages")
    if not isinstance(raw_initial, list):
        return None
    messages: list[dict[str, Any]] = [
        dict(item) for item in raw_initial if isinstance(item, Mapping)
    ]

    raw_limits = header.get("limits")
    initial_budget = _budget_from_dict(raw_limits) if isinstance(raw_limits, Mapping) else Budget()

    raw_protected = header.get("protected")
    protected = tuple(str(p) for p in raw_protected) if isinstance(raw_protected, list) else ()

    used_steps = 0
    used_cost_usd = 0.0
    used_duration_s = 0.0
    max_turn_seen = 0

    for entry in entries[1:]:
        kind = entry.get("type")
        turn_val = entry.get("turn")
        if isinstance(turn_val, int) and turn_val > max_turn_seen:
            max_turn_seen = turn_val

        if kind == "resume":
            feedback = entry.get("feedback")
            if isinstance(feedback, str):
                messages.append({"role": "user", "content": feedback})
        elif kind == "step":
            used_steps += 1
            used_cost_usd += float(entry.get("cost_usd", 0.0))
            used_duration_s += float(entry.get("duration_s", 0.0))

            resp = entry.get("response")
            text = str(resp.get("text", "")) if isinstance(resp, Mapping) else ""
            raw_tcs = entry.get("tool_calls")
            assistant_msg: dict[str, Any] = {"role": "assistant", "content": text}
            if isinstance(raw_tcs, list) and raw_tcs:
                assistant_msg["tool_calls"] = [
                    {
                        "id": str(tc["id"]),
                        "type": "function",
                        "function": {
                            "name": str(tc["name"]),
                            "arguments": str(tc["arguments"]),
                        },
                    }
                    for tc in raw_tcs
                    if isinstance(tc, Mapping)
                ]
            messages.append(assistant_msg)

            raw_results = entry.get("tool_results")
            if isinstance(raw_results, list):
                for tr in raw_results:
                    if isinstance(tr, Mapping):
                        messages.append(
                            {
                                "role": "tool",
                                "tool_call_id": str(tr.get("tool_call_id", "")),
                                "content": str(tr.get("content", "")),
                            }
                        )

    return ReloadedSession(
        session=session,
        task_id=str(header.get("task_id", "")),
        model=str(header.get("model", "")),
        protected=protected,
        initial_budget=initial_budget,
        messages=messages,
        used_steps=used_steps,
        used_cost_usd=used_cost_usd,
        used_duration_s=used_duration_s,
        next_turn_index=max_turn_seen + 1,
    )
