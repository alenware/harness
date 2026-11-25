"""Tests for the native agent loop: limits, malformed tools, context trimming, and crashes."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from harness.contracts import Budget, StopReason
from harness.loop.agent import (
    OMITTED_TOOL_PREFIX,
    Pricing,
    estimate_messages_chars,
    run_agent_turn,
    trim_messages,
)
from harness.loop.client import ChatResponse, ProviderError, ScriptedClient, ToolCall
from harness.loop.prompts import INITIAL_USER_PROMPT, build_system_prompt
from harness.loop.tools import ToolExecutor
from harness.loop.trajectory import (
    TRAJECTORY_FILENAME,
    TrajectoryWriter,
    load_trajectory,
    reload_session_from_trajectory,
)


def _make_initial_messages(instruction: str = "Fix the bug.") -> list[dict[str, Any]]:
    return [
        {"role": "system", "content": build_system_prompt(instruction, ("tests/**",))},
        {"role": "user", "content": INITIAL_USER_PROMPT},
    ]


def test_step_limit_stops_turn_with_step_limit(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "a.py").write_text("x = 1\n", encoding="utf-8")

    client = ScriptedClient(
        [
            ChatResponse(
                tool_calls=(ToolCall(id="c1", name="view", arguments='{"path": "a.py"}'),),
                input_tokens=10,
                output_tokens=5,
            ),
            ChatResponse(
                tool_calls=(ToolCall(id="c2", name="view", arguments='{"path": "a.py"}'),),
                input_tokens=10,
                output_tokens=5,
            ),
            ChatResponse(text="should never be reached", input_tokens=10, output_tokens=5),
        ]
    )
    traj = TrajectoryWriter(tmp_path / TRAJECTORY_FILENAME)
    messages = _make_initial_messages()
    budget = Budget(max_steps=2, max_seconds=60.0, max_cost_usd=0.0, max_gate_rounds=1)
    traj.write_header(
        session="s-step",
        task_id="t1",
        model="scripted",
        limits=budget,
        pricing_configured=False,
        cost_limit_applied=False,
        protected=(),
        initial_messages=messages,
    )

    turn = run_agent_turn(
        client=client,
        tools=ToolExecutor(ws),
        messages=messages,
        budget=budget,
        trajectory=traj,
        session="s-step",
        turn_index=0,
    )
    assert turn.stop_reason is StopReason.STEP_LIMIT
    assert turn.usage.steps == 2
    assert turn.usage.input_tokens == 20
    assert turn.usage.output_tokens == 10
    assert turn.usage.cost_usd == 0.0
    assert turn.usage.known is True
    assert len(client.calls) == 2


def test_time_limit_with_injected_clock_stops_before_next_call(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "a.py").write_text("x = 1\n", encoding="utf-8")

    now = [100.0]

    class AdvancingClient(ScriptedClient):
        def complete(self, messages: Any, tools: Any) -> ChatResponse:
            resp = super().complete(messages, tools)
            now[0] += 6.0
            return resp

    client = AdvancingClient(
        [
            ChatResponse(
                tool_calls=(ToolCall(id="c1", name="view", arguments='{"path": "a.py"}'),),
                input_tokens=10,
                output_tokens=5,
            ),
            ChatResponse(text="never called"),
        ]
    )
    traj = TrajectoryWriter(tmp_path / TRAJECTORY_FILENAME)
    messages = _make_initial_messages()
    budget = Budget(max_steps=10, max_seconds=5.0, max_cost_usd=0.0, max_gate_rounds=1)
    traj.write_header(
        session="s-time",
        task_id="t1",
        model="scripted",
        limits=budget,
        pricing_configured=False,
        cost_limit_applied=False,
        protected=(),
        initial_messages=messages,
    )

    turn = run_agent_turn(
        client=client,
        tools=ToolExecutor(ws),
        messages=messages,
        budget=budget,
        trajectory=traj,
        session="s-time",
        turn_index=0,
        clock=lambda: now[0],
    )
    assert turn.stop_reason is StopReason.TIME_LIMIT
    assert turn.usage.steps == 1
    assert len(client.calls) == 1


def test_cost_limit_applies_only_when_pricing_configured(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "a.py").write_text("x = 1\n", encoding="utf-8")

    responses = [
        ChatResponse(
            tool_calls=(ToolCall(id="c1", name="view", arguments='{"path": "a.py"}'),),
            input_tokens=1000,
            output_tokens=500,
        ),
        ChatResponse(text="done", input_tokens=100, output_tokens=50),
    ]

    # With pricing configured ($10 / 1M in, $20 / 1M out -> step 1 costs $0.02 >= $0.015).
    pricing = Pricing(price_in=10.0, price_out=20.0)
    client_priced = ScriptedClient(responses)
    traj_priced = TrajectoryWriter(tmp_path / "priced.jsonl")
    msgs_priced = _make_initial_messages()
    budget = Budget(max_steps=10, max_seconds=60.0, max_cost_usd=0.015, max_gate_rounds=1)
    traj_priced.write_header(
        session="s-cost",
        task_id="t1",
        model="scripted",
        limits=budget,
        pricing_configured=True,
        cost_limit_applied=True,
        protected=(),
        initial_messages=msgs_priced,
    )
    turn_priced = run_agent_turn(
        client=client_priced,
        tools=ToolExecutor(ws),
        messages=msgs_priced,
        budget=budget,
        trajectory=traj_priced,
        session="s-cost",
        turn_index=0,
        pricing=pricing,
    )
    assert turn_priced.stop_reason is StopReason.COST_LIMIT
    assert turn_priced.usage.steps == 1
    assert turn_priced.usage.cost_usd == pytest.approx(0.02)
    assert len(client_priced.calls) == 1

    # Without pricing configured, cost is 0, Usage.known is True, and cost limit is NOT applied.
    client_unpriced = ScriptedClient(responses)
    traj_unpriced = TrajectoryWriter(tmp_path / "unpriced.jsonl")
    msgs_unpriced = _make_initial_messages()
    traj_unpriced.write_header(
        session="s-nocost",
        task_id="t1",
        model="scripted",
        limits=budget,
        pricing_configured=False,
        cost_limit_applied=False,
        protected=(),
        initial_messages=msgs_unpriced,
    )
    turn_unpriced = run_agent_turn(
        client=client_unpriced,
        tools=ToolExecutor(ws),
        messages=msgs_unpriced,
        budget=budget,
        trajectory=traj_unpriced,
        session="s-nocost",
        turn_index=0,
        pricing=Pricing(),
    )
    assert turn_unpriced.stop_reason is StopReason.DONE
    assert turn_unpriced.usage.steps == 2
    assert turn_unpriced.usage.cost_usd == 0.0
    assert turn_unpriced.usage.known is True


def test_malformed_tool_arguments_return_error_and_loop_continues(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()

    client = ScriptedClient(
        [
            ChatResponse(
                tool_calls=(ToolCall(id="bad1", name="write_file", arguments="{not json"),),
                input_tokens=10,
                output_tokens=5,
            ),
            ChatResponse(
                tool_calls=(
                    ToolCall(
                        id="good1",
                        name="write_file",
                        arguments=json.dumps({"path": "fixed.txt", "content": "ok\n"}),
                    ),
                ),
                input_tokens=15,
                output_tokens=8,
            ),
            ChatResponse(text="Fixed!", input_tokens=20, output_tokens=5),
        ]
    )
    traj = TrajectoryWriter(tmp_path / TRAJECTORY_FILENAME)
    messages = _make_initial_messages()
    budget = Budget(max_steps=10, max_seconds=60.0)
    traj.write_header(
        session="s-malformed",
        task_id="t1",
        model="scripted",
        limits=budget,
        pricing_configured=False,
        cost_limit_applied=False,
        protected=(),
        initial_messages=messages,
    )

    turn = run_agent_turn(
        client=client,
        tools=ToolExecutor(ws),
        messages=messages,
        budget=budget,
        trajectory=traj,
        session="s-malformed",
        turn_index=0,
    )
    assert turn.stop_reason is StopReason.DONE
    assert turn.usage.steps == 3
    assert (ws / "fixed.txt").read_text(encoding="utf-8") == "ok\n"
    # Second model call saw the tool error message from step 1.
    step2_tool_msgs = [m for m in client.calls[1].messages if m["role"] == "tool"]
    assert len(step2_tool_msgs) == 1
    assert "invalid JSON" in step2_tool_msgs[0]["content"]


def test_provider_error_ends_turn_with_error_and_mid_run_exception_leaves_valid_jsonl(
    tmp_path: Path,
) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "a.py").write_text("x = 1\n", encoding="utf-8")

    # 1. ProviderError on step 2 -> StopReason.ERROR and valid JSONL.
    traj_err = TrajectoryWriter(tmp_path / "provider_err.jsonl")
    messages_err = _make_initial_messages()
    budget = Budget(max_steps=10, max_seconds=60.0)
    traj_err.write_header(
        session="s-err",
        task_id="t1",
        model="scripted",
        limits=budget,
        pricing_configured=False,
        cost_limit_applied=False,
        protected=(),
        initial_messages=messages_err,
    )
    client_err = ScriptedClient(
        [
            ChatResponse(
                tool_calls=(ToolCall(id="c1", name="view", arguments='{"path": "a.py"}'),),
                input_tokens=10,
                output_tokens=5,
            ),
            ProviderError("HTTP 503 upstream down"),
        ]
    )
    turn_err = run_agent_turn(
        client=client_err,
        tools=ToolExecutor(ws),
        messages=messages_err,
        budget=budget,
        trajectory=traj_err,
        session="s-err",
        turn_index=0,
    )
    assert turn_err.stop_reason is StopReason.ERROR
    assert "503" in turn_err.error
    entries_err = load_trajectory(traj_err.path)
    assert [e["type"] for e in entries_err] == ["header", "step", "error"]

    # 2. Unhandled RuntimeError mid-run -> previously flushed lines still parse cleanly.
    traj_crash = TrajectoryWriter(tmp_path / "crash.jsonl")
    messages_crash = _make_initial_messages()
    traj_crash.write_header(
        session="s-crash",
        task_id="t1",
        model="scripted",
        limits=budget,
        pricing_configured=False,
        cost_limit_applied=False,
        protected=(),
        initial_messages=messages_crash,
    )
    client_crash = ScriptedClient(
        [
            ChatResponse(
                tool_calls=(ToolCall(id="c1", name="view", arguments='{"path": "a.py"}'),),
                input_tokens=10,
                output_tokens=5,
            ),
            RuntimeError("unexpected crash mid-turn"),
        ]
    )
    with pytest.raises(RuntimeError, match="unexpected crash mid-turn"):
        run_agent_turn(
            client=client_crash,
            tools=ToolExecutor(ws),
            messages=messages_crash,
            budget=budget,
            trajectory=traj_crash,
            session="s-crash",
            turn_index=0,
        )
    entries_crash = load_trajectory(traj_crash.path)
    assert [e["type"] for e in entries_crash] == ["header", "step"]


def test_trim_messages_replaces_oldest_tool_outputs_preserving_system_and_feedback() -> None:
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": "SYSTEM_PROMPT_KEEP"},
        {"role": "user", "content": "INITIAL_INSTRUCTION_KEEP"},
        {"role": "assistant", "content": "call 1"},
        {"role": "tool", "tool_call_id": "1", "content": "OLD_TOOL_OUTPUT_" + ("X" * 600)},
        {"role": "assistant", "content": "call 2"},
        {"role": "tool", "tool_call_id": "2", "content": "NEWER_TOOL_OUTPUT_" + ("Y" * 100)},
        {"role": "user", "content": "LATEST_FEEDBACK_KEEP"},
    ]

    trimmed = trim_messages(messages, max_chars=400)
    assert estimate_messages_chars(trimmed) <= 400
    assert trimmed[0]["content"] == "SYSTEM_PROMPT_KEEP"
    assert trimmed[1]["content"] == "INITIAL_INSTRUCTION_KEEP"
    assert trimmed[-1]["content"] == "LATEST_FEEDBACK_KEEP"
    assert trimmed[3]["content"].startswith(OMITTED_TOOL_PREFIX)
    # Newer tool output stays intact once budget is satisfied by dropping the oldest one.
    assert trimmed[5]["content"].startswith("NEWER_TOOL_OUTPUT_")


def test_pricing_from_env_validation() -> None:
    assert Pricing.from_env({}) == Pricing()
    parsed = Pricing.from_env({"HARNESS_PRICE_IN": "2.5", "HARNESS_PRICE_OUT": "10.0"})
    assert parsed.configured is True
    assert parsed.compute(1_000_000, 500_000) == pytest.approx(7.5)

    with pytest.raises(ValueError, match="both be set"):
        Pricing.from_env({"HARNESS_PRICE_IN": "1.0"})
    with pytest.raises(ValueError, match="valid numbers"):
        Pricing.from_env({"HARNESS_PRICE_IN": "abc", "HARNESS_PRICE_OUT": "1.0"})
    with pytest.raises(ValueError, match="non-negative"):
        Pricing(price_in=-1.0, price_out=1.0)


def test_context_trimming_logs_trim_record_and_reloads_placeholder(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "big.txt").write_text("X" * 800 + "\n", encoding="utf-8")

    client = ScriptedClient(
        [
            ChatResponse(
                tool_calls=(ToolCall(id="tc_big", name="view", arguments='{"path": "big.txt"}'),),
                input_tokens=50,
                output_tokens=15,
            ),
            ChatResponse(
                text="Done after seeing trimmed context.", input_tokens=60, output_tokens=10
            ),
        ]
    )
    traj = TrajectoryWriter(tmp_path / TRAJECTORY_FILENAME)
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": "Short sys."},
        {"role": "user", "content": "Short user."},
    ]
    budget = Budget(max_steps=5, max_seconds=60.0)
    traj.write_header(
        session="s-trim",
        task_id="t1",
        model="scripted",
        limits=budget,
        pricing_configured=False,
        cost_limit_applied=False,
        protected=(),
        initial_messages=messages,
    )

    turn = run_agent_turn(
        client=client,
        tools=ToolExecutor(ws),
        messages=messages,
        budget=budget,
        trajectory=traj,
        session="s-trim",
        turn_index=0,
        max_context_chars=250,
    )
    assert turn.stop_reason is StopReason.DONE
    entries = load_trajectory(traj.path)
    assert [e["type"] for e in entries] == ["header", "step", "trim", "step"]

    trim_entry = entries[2]
    assert trim_entry["step"] == 2
    assert len(trim_entry["replaced_tool_results"]) == 1
    rec = trim_entry["replaced_tool_results"][0]
    assert rec["tool_call_id"] == "tc_big"
    assert rec["placeholder"].startswith(OMITTED_TOOL_PREFIX)

    # Model call 2 received the exact placeholder logged in the trim record.
    tool_msgs = [m for m in client.calls[1].messages if m["role"] == "tool"]
    assert len(tool_msgs) == 1
    assert tool_msgs[0]["content"] == rec["placeholder"]

    # Reloading from trajectory restores the trimmed placeholder so resumed calls match.
    reloaded = reload_session_from_trajectory(traj.path, "s-trim")
    assert reloaded is not None
    reloaded_tools = [m for m in reloaded.messages if m["role"] == "tool"]
    assert len(reloaded_tools) == 1
    assert reloaded_tools[0]["content"] == rec["placeholder"]
