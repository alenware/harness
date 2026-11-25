"""Tests for trajectory writing, incremental flushing, and session reloading."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from harness.contracts import Budget
from harness.loop.client import ToolCall
from harness.loop.trajectory import (
    TRAJECTORY_FILENAME,
    ToolResultRecord,
    TrajectoryWriter,
    load_trajectory,
    reload_session_from_trajectory,
)


def test_trajectory_writes_valid_jsonl_and_reloads_session(tmp_path: Path) -> None:
    traj_path = tmp_path / TRAJECTORY_FILENAME
    writer = TrajectoryWriter(traj_path)
    budget = Budget(max_steps=10, max_seconds=120.0, max_cost_usd=0.5, max_gate_rounds=3)

    initial_messages = [
        {"role": "system", "content": "System prompt"},
        {"role": "user", "content": "Start task"},
    ]
    writer.write_header(
        session="sess-1",
        task_id="01-sample",
        model="demo-model",
        limits=budget,
        pricing_configured=False,
        cost_limit_applied=False,
        protected=("tests/**",),
        initial_messages=initial_messages,
    )
    writer.write_step(
        session="sess-1",
        turn=0,
        step=1,
        response_text="Inspecting",
        finish_reason="tool_calls",
        tool_calls=(ToolCall(id="tc1", name="view", arguments='{"path": "."}'),),
        tool_results=(ToolResultRecord(tool_call_id="tc1", name="view", content="src/\n"),),
        input_tokens=50,
        output_tokens=15,
        cost_usd=0.0,
        duration_s=0.25,
    )
    writer.write_resume(
        session="sess-1",
        turn=1,
        feedback="Gate `tests` did not pass",
        limits=Budget(max_steps=9, max_seconds=100.0, max_cost_usd=0.5, max_gate_rounds=3),
    )

    entries = load_trajectory(traj_path)
    assert len(entries) == 3
    assert entries[0]["type"] == "header"
    assert entries[0]["pricing_configured"] is False
    assert entries[0]["cost_limit_applied"] is False
    assert "not applied" in entries[0]["cost_note"]
    assert entries[1]["type"] == "step"
    assert entries[2]["type"] == "resume"

    reloaded = reload_session_from_trajectory(traj_path, "sess-1")
    assert reloaded is not None
    assert reloaded.task_id == "01-sample"
    assert reloaded.model == "demo-model"
    assert reloaded.protected == ("tests/**",)
    assert reloaded.initial_budget == budget
    assert reloaded.used_steps == 1
    assert reloaded.used_duration_s == 0.25
    assert reloaded.next_turn_index == 2
    assert [m["role"] for m in reloaded.messages] == [
        "system",
        "user",
        "assistant",
        "tool",
        "user",
    ]
    assert reloaded.messages[-1]["content"] == "Gate `tests` did not pass"

    # Mismatched session id or corrupt file returns None.
    assert reload_session_from_trajectory(traj_path, "other-session") is None
    corrupt = tmp_path / "corrupt.jsonl"
    corrupt.write_text("{broken json\n", encoding="utf-8")
    assert reload_session_from_trajectory(corrupt, "sess-1") is None
    assert reload_session_from_trajectory(tmp_path / "missing.jsonl", "sess-1") is None

    # Every written line is individually valid JSON.
    for line in traj_path.read_text(encoding="utf-8").splitlines():
        assert isinstance(json.loads(line), dict)


def test_trajectory_atomic_write_fault_and_reload_ignores_unterminated_last_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    traj_path = tmp_path / TRAJECTORY_FILENAME
    writer = TrajectoryWriter(traj_path)
    budget = Budget(max_steps=5, max_seconds=60.0)
    writer.write_header(
        session="sess-atomic",
        task_id="01-sample",
        model="demo",
        limits=budget,
        pricing_configured=False,
        cost_limit_applied=False,
        protected=(),
        initial_messages=[{"role": "system", "content": "sys"}],
        started_mono=100.0,
    )
    writer.write_step(
        session="sess-atomic",
        turn=0,
        step=1,
        response_text="ok",
        finish_reason="stop",
        tool_calls=(),
        tool_results=(),
        input_tokens=10,
        output_tokens=5,
        cost_usd=0.0,
        duration_s=1.5,
    )
    before_bytes = traj_path.read_bytes()

    # Inject a fault during fsync (mid-write) and during os.replace: file stays intact, no .tmp.
    def _fail_fsync(_fd: int) -> None:
        raise OSError("simulated kill during fsync")

    monkeypatch.setattr(os, "fsync", _fail_fsync)
    with pytest.raises(OSError, match="simulated kill during fsync"):
        writer.write_step(
            session="sess-atomic",
            turn=0,
            step=2,
            response_text="partial",
            finish_reason="stop",
            tool_calls=(),
            tool_results=(),
            input_tokens=10,
            output_tokens=5,
            cost_usd=0.0,
            duration_s=0.5,
        )
    assert traj_path.read_bytes() == before_bytes
    assert [p.name for p in tmp_path.iterdir()] == [TRAJECTORY_FILENAME]
    assert len(load_trajectory(traj_path)) == 2

    monkeypatch.undo()

    def _fail_replace(_self: Path, _dst: object) -> Path:
        raise OSError("simulated crash before replace")

    monkeypatch.setattr(Path, "replace", _fail_replace)
    with pytest.raises(OSError, match="simulated crash before replace"):
        writer.write_error(
            session="sess-atomic",
            turn=0,
            step=2,
            error="boom",
            duration_s=0.1,
        )
    assert traj_path.read_bytes() == before_bytes
    assert [p.name for p in tmp_path.iterdir()] == [TRAJECTORY_FILENAME]

    # Reload tolerates an unterminated trailing partial line by ignoring it.
    traj_path.write_bytes(before_bytes + b'{"type": "step", "truncated": ')
    reloaded = reload_session_from_trajectory(traj_path, "sess-atomic")
    assert reloaded is not None
    assert reloaded.used_steps == 1
    assert reloaded.started_mono == 100.0
