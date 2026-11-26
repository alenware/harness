"""Tests for ``harness.opencode_events`` against recorded opencode v2.0.5 streams."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness.opencode_events import (
    ErrorEvent,
    InvalidJsonEvent,
    StepFinishEvent,
    StepStartEvent,
    TextEvent,
    ToolUseEvent,
    UnknownEvent,
    parse_event_line,
    parse_event_stream,
    parse_session_export,
)

FIXTURES_DIR = Path(__file__).parent / "fixtures" / "opencode"


def _read_lines(name: str) -> list[str]:
    return (FIXTURES_DIR / name).read_text(encoding="utf-8").splitlines()


def test_parse_recorded_run_stream() -> None:
    parsed = parse_event_stream(_read_lines("run.jsonl"))

    assert parsed.session_id == "ses_debb4fc93ffe72PlKWq5MJPPrL"
    assert parsed.ended_normally is True
    assert parsed.step_limit_reached is False
    assert parsed.errors == ()
    assert parsed.invalid_lines == 0
    assert parsed.unknown_events == 0

    assert parsed.usage.steps == 3
    assert parsed.usage.input_tokens == 17452 + 191
    assert parsed.usage.output_tokens == 79 + 60
    assert parsed.usage.cost_usd == pytest.approx(0.002696568 + 0.000120642)
    assert parsed.usage.known is False

    assert parsed.tokens.reasoning == 51 + 5
    assert parsed.tokens.cache_read == 256 + 17664
    assert parsed.tokens.cache_write == 0
    assert "hello.txt" in parsed.final_text

    event_types = [type(ev) for ev in parsed.events]
    assert event_types == [
        StepStartEvent,
        ToolUseEvent,
        StepFinishEvent,
        StepStartEvent,
        ToolUseEvent,
        StepFinishEvent,
        StepStartEvent,
        TextEvent,
    ]
    first_tool = parsed.events[1]
    assert isinstance(first_tool, ToolUseEvent)
    assert first_tool.tool == "write"
    assert first_tool.status == "completed"


def test_parse_recorded_resume_stream() -> None:
    parsed = parse_event_stream(_read_lines("resume.jsonl"))

    assert parsed.session_id == "ses_debb4fc93ffe72PlKWq5MJPPrL"
    assert parsed.ended_normally is True
    assert parsed.step_limit_reached is False
    assert parsed.usage.steps == 3
    assert parsed.usage.input_tokens == 340 + 247
    assert parsed.usage.output_tokens == 103 + 60
    assert parsed.usage.cost_usd == pytest.approx(0.000191592 + 0.00012741)
    assert parsed.usage.known is False


def test_parse_recorded_bad_model_stream() -> None:
    parsed = parse_event_stream(_read_lines("bad_model.jsonl"))

    assert parsed.session_id == "ses_debb4b1ccffec8JjZquEkrMmYJ"
    assert parsed.ended_normally is False
    assert parsed.step_limit_reached is False
    assert parsed.usage.known is False
    assert len(parsed.errors) == 1
    assert "provider.no-route" in parsed.errors[0]
    assert "nonexistent-provider/nonexistent-model" in parsed.errors[0]
    assert isinstance(parsed.events[0], ErrorEvent)


def test_parse_recorded_step_limit_stream() -> None:
    parsed = parse_event_stream(_read_lines("step_limit.jsonl"))

    assert parsed.session_id == "ses_debb4a745ffexbBl5s72b9FJD3"
    assert parsed.step_limit_reached is True
    assert parsed.ended_normally is False
    assert parsed.usage.steps == 1
    assert parsed.usage.known is False


def test_parse_recorded_denied_permission_stream() -> None:
    parsed = parse_event_stream(_read_lines("denied_perm.jsonl"))

    assert parsed.session_id == "ses_debb49399ffealGCIjGkoo0LQp"
    assert parsed.ended_normally is True
    assert parsed.step_limit_reached is False
    assert parsed.errors == ()
    assert parsed.usage.known is False

    denied = [ev for ev in parsed.events if isinstance(ev, ToolUseEvent) and ev.status == "error"]
    assert len(denied) == 1
    assert denied[0].tool == "edit"
    assert denied[0].error == "Permission denied: edit"


def test_unknown_type_and_invalid_json_do_not_crash() -> None:
    lines = [
        "",
        "   ",
        "not valid json at all {",
        "[1, 2, 3]",
        json.dumps({"type": "future_v3_event", "timestamp": 123, "sessionID": "ses_abc", "x": 1}),
        *_read_lines("run.jsonl"),
    ]
    parsed = parse_event_stream(lines)

    assert parsed.invalid_lines == 2
    assert parsed.unknown_events == 1
    assert parsed.session_id == "ses_abc"
    assert parsed.ended_normally is True
    assert parsed.usage.known is False

    invalid = [ev for ev in parsed.events if isinstance(ev, InvalidJsonEvent)]
    assert len(invalid) == 2
    unknown = [ev for ev in parsed.events if isinstance(ev, UnknownEvent)]
    assert len(unknown) == 1
    assert unknown[0].event_type == "future_v3_event"
    assert unknown[0].raw["x"] == 1


def test_missing_tokens_or_cost_sets_usage_known_false() -> None:
    lines = [
        json.dumps({"type": "step_start", "sessionID": "ses_1", "part": {"type": "step-start"}}),
        json.dumps(
            {
                "type": "step_finish",
                "sessionID": "ses_1",
                "part": {"type": "step-finish", "reason": "stop", "tokens": {"input": 10}},
            }
        ),
    ]
    parsed = parse_event_stream(lines)
    assert parsed.ended_normally is True
    assert parsed.usage.steps == 1
    assert parsed.usage.known is False


def test_step_finish_reason_step_limit_detected() -> None:
    lines = [
        json.dumps({"type": "step_start", "sessionID": "ses_2", "part": {"type": "step-start"}}),
        json.dumps(
            {
                "type": "step_finish",
                "sessionID": "ses_2",
                "part": {
                    "type": "step-finish",
                    "reason": "max-steps",
                    "cost": 0.01,
                    "tokens": {"input": 100, "output": 20},
                },
            }
        ),
    ]
    parsed = parse_event_stream(lines)
    assert parsed.step_limit_reached is True
    assert parsed.ended_normally is False
    assert parsed.usage.known is True
    assert parsed.usage.input_tokens == 100
    assert parsed.usage.output_tokens == 20


def test_truncated_stream_is_not_ended_normally() -> None:
    lines = _read_lines("run.jsonl")[:2]
    parsed = parse_event_stream(lines)
    assert parsed.ended_normally is False
    assert parsed.usage.known is False


def test_parse_event_line_blank_returns_none() -> None:
    assert parse_event_line("   \n") is None


def test_parse_recorded_session_export() -> None:
    raw = (FIXTURES_DIR / "session_export.json").read_text(encoding="utf-8")
    summary = parse_session_export(raw)

    assert summary.session_id == "ses_debb4fc93ffe72PlKWq5MJPPrL"
    assert summary.outcome == "succeeded"
    assert summary.cost_usd == pytest.approx(0.003364464)
    assert summary.tokens is not None
    assert summary.has_input_output_tokens is True
    assert summary.tokens.input == 18896
    assert summary.tokens.output == 336
    assert summary.tokens.reasoning == 102
    assert summary.tokens.cache_read == 89088
    assert summary.message_count == 10


def test_parse_session_export_missing_output_marks_incomplete() -> None:
    summary_only_input = parse_session_export(
        json.dumps({"info": {"id": "ses_partial", "cost": 0.01, "tokens": {"input": 50}}})
    )
    assert summary_only_input.tokens is None
    assert summary_only_input.has_input_output_tokens is False

    summary_with_reasoning = parse_session_export(
        json.dumps(
            {
                "info": {
                    "id": "ses_partial",
                    "cost": 0.01,
                    "tokens": {"input": 50, "reasoning": 5},
                }
            }
        )
    )
    assert summary_with_reasoning.tokens is not None
    assert summary_with_reasoning.has_input_output_tokens is False


def test_unmatched_final_step_start_marks_usage_unknown() -> None:
    lines = [
        json.dumps({"type": "step_start", "sessionID": "ses_3", "part": {"type": "step-start"}}),
        json.dumps(
            {
                "type": "step_finish",
                "sessionID": "ses_3",
                "part": {
                    "type": "step-finish",
                    "reason": "tool-calls",
                    "cost": 0.01,
                    "tokens": {"input": 100, "output": 20},
                },
            }
        ),
        json.dumps({"type": "step_start", "sessionID": "ses_3", "part": {"type": "step-start"}}),
        json.dumps(
            {
                "type": "text",
                "sessionID": "ses_3",
                "part": {"type": "text", "text": "Done."},
            }
        ),
    ]
    parsed = parse_event_stream(lines)
    assert parsed.ended_normally is True
    assert parsed.usage.steps == 2
    assert parsed.usage.input_tokens == 100
    assert parsed.usage.output_tokens == 20
    assert parsed.usage.known is False


def test_parse_session_export_rejects_non_object() -> None:
    with pytest.raises(ValueError, match="expected JSON object"):
        parse_session_export("[]")


def test_parse_session_export_rejects_non_finite_negative_and_overflow_numbers() -> None:
    huge_int = "9" * 400
    cases = [
        '{"info": {"id": "ses_inf", "cost": 1e400, "tokens": {"input": 100, "output": 20}}}',
        (
            f'{{"info": {{"id": "ses_big", "cost": {huge_int}, '
            '"tokens": {"input": 100, "output": 20}}}'
        ),
        '{"info": {"id": "ses_neg", "cost": -0.05, "tokens": {"input": 100, "output": 20}}}',
        '{"info": {"id": "ses_nan", "cost": NaN, "tokens": {"input": 100, "output": 20}}}',
    ]
    for raw in cases:
        summary = parse_session_export(raw)
        assert summary.cost_usd is None
        assert summary.has_input_output_tokens is True

    bad_tokens_raw = (
        f'{{"info": {{"id": "ses_tok", "cost": 0.05, '
        f'"tokens": {{"input": {huge_int}, "output": -1}}}}}}'
    )
    bad_tokens = parse_session_export(bad_tokens_raw)
    assert bad_tokens.cost_usd == pytest.approx(0.05)
    assert bad_tokens.tokens is None
    assert bad_tokens.has_input_output_tokens is False


def test_parse_event_stream_rejects_non_finite_and_overflow_step_finish_cost() -> None:
    huge_int = "9" * 400
    lines = [
        json.dumps({"type": "step_start", "sessionID": "ses_num", "part": {"type": "step-start"}}),
        (
            '{"type": "step_finish", "sessionID": "ses_num", '
            f'"part": {{"type": "step-finish", "reason": "stop", "cost": {huge_int}, '
            '"tokens": {"input": 10, "output": 5}}}'
        ),
    ]
    parsed = parse_event_stream(lines)
    assert parsed.ended_normally is True
    assert parsed.usage.known is False
    assert parsed.usage.cost_usd == 0.0
