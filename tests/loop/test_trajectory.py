"""Tests for trajectory writing, incremental flushing, and session reloading."""

from __future__ import annotations

import json
from pathlib import Path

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
