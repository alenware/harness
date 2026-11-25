"""Atomic JSONL trajectory writer and session reloader."""

from __future__ import annotations

import json
import math
import os
import tempfile
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from harness.contracts import Budget
from harness.loop.client import ToolCall

TRAJECTORY_FILENAME = "trajectory.jsonl"
_REPLACE_RETRY_DELAYS_S: tuple[float, ...] = (0.05, 0.1, 0.2, 0.3, 0.35)


def _default_replace(src: Path, dst: Path) -> None:
    src.replace(dst)


def _complete_lines_prefix(raw_bytes: bytes) -> bytes:
    """Return bytes up to and including the last newline, dropping any unterminated tail."""
    last_nl = raw_bytes.rfind(b"\n")
    if last_nl == -1:
        return b""
    return raw_bytes[: last_nl + 1]


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _wall_elapsed_since(iso_timestamp: object) -> float:
    if not isinstance(iso_timestamp, str) or not iso_timestamp.strip():
        return 0.0
    try:
        started = datetime.fromisoformat(iso_timestamp)
    except ValueError:
        return 0.0
    if started.tzinfo is None:
        started = started.replace(tzinfo=UTC)
    return max(0.0, (datetime.now(UTC) - started).total_seconds())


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
    started_wall: float | None = None
    wall_elapsed_s: float = 0.0


class TrajectoryWriter:
    """Atomically writes and fsyncs ``trajectory.jsonl`` after every event."""

    def __init__(
        self,
        path: Path,
        *,
        redactor: Callable[[str], str] | None = None,
        sleep: Callable[[float], None] = time.sleep,
        replace: Callable[[Path, Path], object] | None = None,
    ) -> None:
        self._path = path
        self._redactor = redactor
        self._sleep = sleep
        self._replace: Callable[[Path, Path], object] = (
            replace if replace is not None else _default_replace
        )

    @property
    def path(self) -> Path:
        return self._path

    def _replace_with_retry(self, src: Path, dst: Path) -> None:
        # On Windows, os.replace can transiently raise PermissionError (WinError 5)
        # while another process holds the target open for reading.
        for delay in _REPLACE_RETRY_DELAYS_S:
            try:
                self._replace(src, dst)
                return
            except PermissionError:
                self._sleep(delay)
        self._replace(src, dst)

    def _write_line(self, record: Mapping[str, Any], *, replace_existing: bool = False) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        serialized = json.dumps(record, ensure_ascii=True)
        if self._redactor is not None:
            serialized = self._redactor(serialized)
        line_bytes = (serialized + "\n").encode("utf-8")
        if replace_existing or not self._path.exists():
            existing = b""
        else:
            existing = _complete_lines_prefix(self._path.read_bytes())

        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="wb",
                dir=self._path.parent,
                prefix=f".{self._path.name}.",
                suffix=".tmp",
                delete=False,
            ) as tmp_fh:
                tmp_path = Path(tmp_fh.name)
                if existing:
                    tmp_fh.write(existing)
                tmp_fh.write(line_bytes)
                tmp_fh.flush()
                os.fsync(tmp_fh.fileno())
            self._replace_with_retry(tmp_path, self._path)
            tmp_path = None
        finally:
            if tmp_path is not None:
                tmp_path.unlink(missing_ok=True)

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
        started_wall: float | None = None,
    ) -> None:
        """Create ``trajectory.jsonl`` atomically with its first header line."""
        cost_note = (
            "pricing configured; cost limit applied when max_cost_usd > 0"
            if pricing_configured
            else "prices not configured; cost reported as 0 and cost limit not applied"
        )
        header: dict[str, Any] = {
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
        }
        if started_wall is not None:
            header["started_wall"] = started_wall
        self._write_line(header, replace_existing=True)

    def write_trim(
        self,
        *,
        session: str,
        turn: int,
        step: int,
        max_context_chars: int,
        replaced_tool_results: Sequence[Mapping[str, Any]],
    ) -> None:
        """Append a context-trim event naming which earlier tool results were replaced."""
        self._write_line(
            {
                "type": "trim",
                "session": session,
                "turn": turn,
                "step": step,
                "max_context_chars": max_context_chars,
                "replaced_tool_results": [dict(item) for item in replaced_tool_results],
                "timestamp": _utc_now_iso(),
            }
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


def load_trajectory(
    path: Path,
    *,
    ignore_incomplete_last_line: bool = False,
) -> list[dict[str, Any]]:
    """Read and JSON-parse lines of ``trajectory.jsonl``.

    When ``ignore_incomplete_last_line`` is True, a trailing line lacking a
    terminating newline is ignored so interrupted files can still be reloaded.
    """
    entries: list[dict[str, Any]] = []
    # Split on raw newline bytes before UTF-8 decoding so an interrupted tail
    # cut halfway through a multi-byte character is dropped cleanly.
    raw_chunks = path.read_bytes().split(b"\n")
    if ignore_incomplete_last_line:
        raw_chunks = raw_chunks[:-1]
    for raw_chunk in raw_chunks:
        line = raw_chunk.decode("utf-8").strip()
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
        entries = load_trajectory(path, ignore_incomplete_last_line=True)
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

    raw_started_wall = header.get("started_wall")
    started_wall: float | None = None
    if isinstance(raw_started_wall, (int, float)) and not isinstance(raw_started_wall, bool):
        candidate_wall = float(raw_started_wall)
        if math.isfinite(candidate_wall):
            started_wall = candidate_wall
    wall_elapsed_s = _wall_elapsed_since(header.get("started_at"))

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
        elif kind == "trim":
            replaced = entry.get("replaced_tool_results")
            if isinstance(replaced, list):
                placeholders = {
                    str(item["tool_call_id"]): str(item["placeholder"])
                    for item in replaced
                    if isinstance(item, Mapping)
                    and "tool_call_id" in item
                    and "placeholder" in item
                }
                for msg in messages:
                    if msg.get("role") == "tool":
                        tc_id = str(msg.get("tool_call_id", ""))
                        if tc_id in placeholders:
                            msg["content"] = placeholders[tc_id]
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
        started_wall=started_wall,
        wall_elapsed_s=wall_elapsed_s,
    )
