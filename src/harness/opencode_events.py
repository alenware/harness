"""Parser for ``opencode run --format json`` NDJSON event streams and session exports.

Built against real scrubbed recordings from ``opencode v2.0.5`` under
``tests/fixtures/opencode/``. Unknown event types and malformed lines are
preserved without crashing, and missing token/cost fields produce
``Usage(known=False)``.
"""

from __future__ import annotations

import json
import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from harness.contracts import Usage

STEP_LIMIT_BANNER = "CRITICAL - MAXIMUM STEPS REACHED"
_STEP_LIMIT_REASONS: frozenset[str] = frozenset({"max-steps", "step-limit", "step_limit"})


def _as_str(value: Any) -> str | None:
    return value if isinstance(value, str) else None


def _as_int(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    if value < 0:
        return None
    try:
        if not math.isfinite(value):
            return None
    except (OverflowError, ValueError):
        return None
    return value


def _as_float(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        parsed = float(value)
    except (OverflowError, ValueError):
        return None
    if not math.isfinite(parsed) or parsed < 0.0:
        return None
    return parsed


def _as_dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


@dataclass(frozen=True, slots=True)
class TokenUsage:
    """Token breakdown recorded by opencode v2."""

    input: int = 0
    output: int = 0
    reasoning: int = 0
    cache_read: int = 0
    cache_write: int = 0


@dataclass(frozen=True, slots=True)
class StepStartEvent:
    """``step_start`` event emitted at the beginning of a model step."""

    timestamp: int | None
    session_id: str | None
    message_id: str | None
    part_id: str | None
    raw: dict[str, Any] = field(repr=False)


@dataclass(frozen=True, slots=True)
class ToolUseEvent:
    """``tool_use`` event emitted when a tool call completes or errors."""

    timestamp: int | None
    session_id: str | None
    message_id: str | None
    call_id: str | None
    tool: str
    status: str
    error: str | None
    output: str | None
    input: dict[str, Any]
    raw: dict[str, Any] = field(repr=False)


@dataclass(frozen=True, slots=True)
class StepFinishEvent:
    """``step_finish`` event carrying per-step token counts and cost."""

    timestamp: int | None
    session_id: str | None
    message_id: str | None
    reason: str | None
    cost: float | None
    tokens: TokenUsage | None
    has_input_output_tokens: bool
    raw: dict[str, Any] = field(repr=False)


@dataclass(frozen=True, slots=True)
class TextEvent:
    """``text`` event emitted for assistant prose output."""

    timestamp: int | None
    session_id: str | None
    message_id: str | None
    text: str
    raw: dict[str, Any] = field(repr=False)


@dataclass(frozen=True, slots=True)
class ErrorEvent:
    """Top-level ``error`` event emitted on provider or runtime failure."""

    timestamp: int | None
    session_id: str | None
    error_type: str | None
    message: str
    raw: dict[str, Any] = field(repr=False)


@dataclass(frozen=True, slots=True)
class UnknownEvent:
    """Any JSON object event whose ``type`` is not explicitly modeled."""

    event_type: str
    timestamp: int | None
    session_id: str | None
    raw: dict[str, Any] = field(repr=False)


@dataclass(frozen=True, slots=True)
class InvalidJsonEvent:
    """A non-empty line that could not be parsed as a JSON object."""

    line: str
    error: str


OpencodeEvent = (
    StepStartEvent
    | ToolUseEvent
    | StepFinishEvent
    | TextEvent
    | ErrorEvent
    | UnknownEvent
    | InvalidJsonEvent
)


@dataclass(frozen=True, slots=True)
class ParsedStream:
    """Summary of one ``opencode run --format json`` turn."""

    events: tuple[OpencodeEvent, ...]
    session_id: str | None
    usage: Usage
    tokens: TokenUsage
    ended_normally: bool
    step_limit_reached: bool
    errors: tuple[str, ...]
    invalid_lines: int
    unknown_events: int
    final_text: str


@dataclass(frozen=True, slots=True)
class SessionExportSummary:
    """Summary extracted from an ``opencode session export`` JSON document."""

    session_id: str | None
    outcome: str | None
    cost_usd: float | None
    tokens: TokenUsage | None
    message_count: int
    raw: dict[str, Any] = field(repr=False)
    has_input_output_tokens: bool = False


def _extract_session_id(data: Mapping[str, Any], part: Mapping[str, Any]) -> str | None:
    for container in (data, part):
        for key in ("sessionID", "sessionId", "session_id"):
            sid = _as_str(container.get(key))
            if sid:
                return sid
    return None


def _parse_tokens(raw_tokens: Any) -> tuple[TokenUsage | None, bool]:
    if not isinstance(raw_tokens, Mapping):
        return None, False
    inp = _as_int(raw_tokens.get("input"))
    out = _as_int(raw_tokens.get("output"))
    reasoning = _as_int(raw_tokens.get("reasoning"))
    cache = raw_tokens.get("cache")
    cache_read = _as_int(cache.get("read")) if isinstance(cache, Mapping) else None
    cache_write = _as_int(cache.get("write")) if isinstance(cache, Mapping) else None
    has_io = inp is not None and out is not None
    if not has_io and reasoning is None and cache_read is None and cache_write is None:
        return None, False
    return (
        TokenUsage(
            input=inp or 0,
            output=out or 0,
            reasoning=reasoning or 0,
            cache_read=cache_read or 0,
            cache_write=cache_write or 0,
        ),
        has_io,
    )


def parse_event_line(line: str) -> OpencodeEvent | None:
    """Parse one line from ``opencode run --format json`` into a typed event.

    Blank lines return ``None``. Malformed JSON or non-object JSON values return
    :class:`InvalidJsonEvent`. Unknown event types return :class:`UnknownEvent`.
    """
    stripped = line.strip()
    if not stripped:
        return None

    try:
        parsed = json.loads(stripped)
    except (json.JSONDecodeError, ValueError) as exc:
        return InvalidJsonEvent(line=stripped, error=str(exc))

    if not isinstance(parsed, dict):
        return InvalidJsonEvent(
            line=stripped,
            error=f"expected JSON object, got {type(parsed).__name__}",
        )

    event_type = _as_str(parsed.get("type")) or ""
    timestamp = _as_int(parsed.get("timestamp"))
    part = _as_dict(parsed.get("part"))
    session_id = _extract_session_id(parsed, part)
    message_id = _as_str(part.get("messageID"))

    if event_type == "step_start":
        return StepStartEvent(
            timestamp=timestamp,
            session_id=session_id,
            message_id=message_id,
            part_id=_as_str(part.get("id")),
            raw=parsed,
        )

    if event_type == "tool_use":
        state = _as_dict(part.get("state"))
        return ToolUseEvent(
            timestamp=timestamp,
            session_id=session_id,
            message_id=message_id,
            call_id=_as_str(part.get("id")),
            tool=_as_str(part.get("tool")) or "",
            status=_as_str(state.get("status")) or "",
            error=_as_str(state.get("error")),
            output=_as_str(state.get("output")),
            input=_as_dict(state.get("input")),
            raw=parsed,
        )

    if event_type == "step_finish":
        tokens, has_io = _parse_tokens(part.get("tokens"))
        return StepFinishEvent(
            timestamp=timestamp,
            session_id=session_id,
            message_id=message_id,
            reason=_as_str(part.get("reason")),
            cost=_as_float(part.get("cost")),
            tokens=tokens,
            has_input_output_tokens=has_io,
            raw=parsed,
        )

    if event_type == "text":
        return TextEvent(
            timestamp=timestamp,
            session_id=session_id,
            message_id=message_id,
            text=_as_str(part.get("text")) or "",
            raw=parsed,
        )

    if event_type == "error":
        err_obj = _as_dict(parsed.get("error"))
        error_type = _as_str(err_obj.get("type"))
        message = _as_str(err_obj.get("message")) or _as_str(parsed.get("message")) or ""
        if not message and err_obj:
            message = json.dumps(err_obj, sort_keys=True)
        return ErrorEvent(
            timestamp=timestamp,
            session_id=session_id,
            error_type=error_type,
            message=message,
            raw=parsed,
        )

    return UnknownEvent(
        event_type=event_type,
        timestamp=timestamp,
        session_id=session_id,
        raw=parsed,
    )


def parse_event_stream(lines: Iterable[str]) -> ParsedStream:
    """Parse an entire ``opencode run --format json`` NDJSON stream."""
    events: list[OpencodeEvent] = []
    session_id: str | None = None

    step_starts = 0
    step_finishes = 0
    unmatched_step_start = False
    total_input = 0
    total_output = 0
    total_reasoning = 0
    total_cache_read = 0
    total_cache_write = 0
    total_cost = 0.0
    all_finishes_have_usage = True

    step_limit_reached = False
    errors: list[str] = []
    invalid_lines = 0
    unknown_events = 0
    final_text = ""

    # Track whether the latest step produced a terminal text response or stop finish.
    completed_latest_step = False
    saw_any_step_or_text = False

    for line in lines:
        event = parse_event_line(line)
        if event is None:
            continue
        events.append(event)

        if isinstance(event, InvalidJsonEvent):
            invalid_lines += 1
            continue

        if session_id is None and event.session_id:
            session_id = event.session_id

        if isinstance(event, StepStartEvent):
            step_starts += 1
            unmatched_step_start = True
            saw_any_step_or_text = True
            completed_latest_step = False
        elif isinstance(event, ToolUseEvent):
            saw_any_step_or_text = True
            completed_latest_step = False
        elif isinstance(event, StepFinishEvent):
            step_finishes += 1
            unmatched_step_start = False
            saw_any_step_or_text = True
            if event.reason in _STEP_LIMIT_REASONS:
                step_limit_reached = True
            elif event.reason == "stop":
                completed_latest_step = True

            if (
                event.tokens is not None
                and event.has_input_output_tokens
                and event.cost is not None
            ):
                total_input += event.tokens.input
                total_output += event.tokens.output
                total_reasoning += event.tokens.reasoning
                total_cache_read += event.tokens.cache_read
                total_cache_write += event.tokens.cache_write
                total_cost += event.cost
            else:
                all_finishes_have_usage = False
                if event.tokens is not None:
                    total_input += event.tokens.input
                    total_output += event.tokens.output
                    total_reasoning += event.tokens.reasoning
                    total_cache_read += event.tokens.cache_read
                    total_cache_write += event.tokens.cache_write
                if event.cost is not None:
                    total_cost += event.cost
        elif isinstance(event, TextEvent):
            saw_any_step_or_text = True
            final_text = event.text
            if STEP_LIMIT_BANNER in event.text:
                step_limit_reached = True
                completed_latest_step = False
            else:
                completed_latest_step = True
        elif isinstance(event, ErrorEvent):
            label = f"{event.error_type}: {event.message}" if event.error_type else event.message
            errors.append(label.strip(": ") or "opencode error event")
            completed_latest_step = False
        elif isinstance(event, UnknownEvent):
            unknown_events += 1

    steps = step_starts if step_starts > 0 else step_finishes
    usage_known = (
        step_finishes > 0
        and all_finishes_have_usage
        and not unmatched_step_start
        and step_finishes >= step_starts
    )
    usage = Usage(
        steps=steps,
        input_tokens=total_input,
        output_tokens=total_output,
        cost_usd=total_cost,
        known=usage_known,
    )
    tokens = TokenUsage(
        input=total_input,
        output=total_output,
        reasoning=total_reasoning,
        cache_read=total_cache_read,
        cache_write=total_cache_write,
    )
    ended_normally = (
        saw_any_step_or_text and completed_latest_step and not step_limit_reached and not errors
    )

    return ParsedStream(
        events=tuple(events),
        session_id=session_id,
        usage=usage,
        tokens=tokens,
        ended_normally=ended_normally,
        step_limit_reached=step_limit_reached,
        errors=tuple(errors),
        invalid_lines=invalid_lines,
        unknown_events=unknown_events,
        final_text=final_text,
    )


def parse_session_export(raw_json: str) -> SessionExportSummary:
    """Parse JSON produced by ``opencode session export --standalone <id>``."""
    data = json.loads(raw_json)
    if not isinstance(data, dict):
        raise ValueError(f"expected JSON object in session export, got {type(data).__name__}")
    info = _as_dict(data.get("info"))
    messages = data.get("messages")
    message_count = len(messages) if isinstance(messages, list) else 0
    tokens, has_io = _parse_tokens(info.get("tokens"))
    return SessionExportSummary(
        session_id=_as_str(info.get("id")),
        outcome=_as_str(info.get("outcome")),
        cost_usd=_as_float(info.get("cost")),
        tokens=tokens,
        message_count=message_count,
        raw=data,
        has_input_output_tokens=has_io,
    )
