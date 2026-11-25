"""Native agent turn loop, pricing, context trimming, and limit enforcement."""

from __future__ import annotations

import contextlib
import copy
import math
import os
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from harness.contracts import Budget, StopReason, Turn, Usage
from harness.loop.client import ChatClient, ProviderError, ToolCall
from harness.loop.tools import TOOL_DEFINITIONS, ToolExecutor
from harness.loop.trajectory import ToolResultRecord, TrajectoryWriter

DEFAULT_MAX_CONTEXT_CHARS = 100_000
OMITTED_TOOL_PREFIX = "[omitted earlier tool output;"


@dataclass(frozen=True, slots=True)
class Pricing:
    """USD per million input/output tokens. Unconfigured when either side is ``None``."""

    price_in: float | None = None
    price_out: float | None = None

    def __post_init__(self) -> None:
        if (self.price_in is None) != (self.price_out is None):
            raise ValueError("price_in and price_out must both be set or both be None")
        if self.price_in is not None and (not math.isfinite(self.price_in) or self.price_in < 0.0):
            raise ValueError(f"price_in must be a finite non-negative number, got {self.price_in}")
        if self.price_out is not None and (
            not math.isfinite(self.price_out) or self.price_out < 0.0
        ):
            raise ValueError(
                f"price_out must be a finite non-negative number, got {self.price_out}"
            )

    @property
    def configured(self) -> bool:
        return self.price_in is not None and self.price_out is not None

    def compute(self, input_tokens: int, output_tokens: int) -> float:
        """Compute USD cost for token counts; returns 0.0 when pricing is unconfigured."""
        if self.price_in is None or self.price_out is None:
            return 0.0
        return (input_tokens * self.price_in + output_tokens * self.price_out) / 1_000_000.0

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> Pricing:
        """Parse optional ``HARNESS_PRICE_IN`` and ``HARNESS_PRICE_OUT`` environment variables."""
        env = os.environ if environ is None else environ
        raw_in = env.get("HARNESS_PRICE_IN", "").strip()
        raw_out = env.get("HARNESS_PRICE_OUT", "").strip()
        if not raw_in and not raw_out:
            return cls()
        if not raw_in or not raw_out:
            raise ValueError(
                "HARNESS_PRICE_IN and HARNESS_PRICE_OUT must both be set or both be empty"
            )
        try:
            price_in = float(raw_in)
            price_out = float(raw_out)
        except ValueError as exc:
            raise ValueError(
                "HARNESS_PRICE_IN and HARNESS_PRICE_OUT must be valid numbers"
            ) from exc
        return cls(price_in=price_in, price_out=price_out)


def estimate_messages_chars(messages: Sequence[Mapping[str, Any]]) -> int:
    """Estimate prompt size in characters across message contents and tool calls."""
    total = 0
    for msg in messages:
        content = msg.get("content")
        if isinstance(content, str):
            total += len(content)
        tool_calls = msg.get("tool_calls")
        if isinstance(tool_calls, list):
            for tc in tool_calls:
                if isinstance(tc, Mapping):
                    func = tc.get("function")
                    if isinstance(func, Mapping):
                        name = func.get("name")
                        args = func.get("arguments")
                        if isinstance(name, str):
                            total += len(name)
                        if isinstance(args, str):
                            total += len(args)
    return total


def trim_messages_with_report(
    messages: Sequence[Mapping[str, Any]],
    max_chars: int = DEFAULT_MAX_CONTEXT_CHARS,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Return ``(trimmed_messages, replaced_records)`` after replacing oldest tool outputs.

    Never drops or alters system messages, the initial user instruction, or user feedback.
    """
    trimmed = [copy.deepcopy(dict(m)) for m in messages]
    replaced: list[dict[str, Any]] = []
    if max_chars <= 0:
        return trimmed, replaced
    current_size = estimate_messages_chars(trimmed)
    if current_size <= max_chars:
        return trimmed, replaced

    for msg in trimmed:
        if current_size <= max_chars:
            break
        if msg.get("role") != "tool":
            continue
        content = msg.get("content")
        if not isinstance(content, str) or content.startswith(OMITTED_TOOL_PREFIX):
            continue
        placeholder = f"{OMITTED_TOOL_PREFIX} original length: {len(content)} chars]"
        if len(placeholder) >= len(content):
            continue
        current_size -= len(content) - len(placeholder)
        msg["content"] = placeholder
        replaced.append(
            {
                "tool_call_id": str(msg.get("tool_call_id", "")),
                "original_chars": len(content),
                "placeholder": placeholder,
            }
        )

    return trimmed, replaced


def trim_messages(
    messages: Sequence[Mapping[str, Any]],
    max_chars: int = DEFAULT_MAX_CONTEXT_CHARS,
) -> list[dict[str, Any]]:
    """Return a copy of ``messages`` within ``max_chars`` by replacing oldest tool outputs.

    Never drops or alters system messages, the initial user instruction, or user feedback.
    """
    trimmed, _replaced = trim_messages_with_report(messages, max_chars=max_chars)
    return trimmed


def run_agent_turn(
    *,
    client: ChatClient,
    tools: ToolExecutor,
    messages: list[dict[str, Any]],
    budget: Budget,
    trajectory: TrajectoryWriter,
    session: str,
    turn_index: int,
    step_offset: int = 0,
    pricing: Pricing = Pricing(),
    max_context_chars: int = DEFAULT_MAX_CONTEXT_CHARS,
    clock: Callable[[], float] = time.monotonic,
    redactor: Callable[[str], str] | None = None,
) -> Turn:
    """Run one uninterrupted agent turn until ``DONE``, a limit is hit, or ``ProviderError``."""
    turn_start = clock()
    turn_steps = 0
    turn_input_tokens = 0
    turn_output_tokens = 0
    turn_cost_usd = 0.0
    usage_known = True

    cost_limit_active = pricing.configured and budget.max_cost_usd > 0.0

    def _redact(text: str) -> str:
        return redactor(text) if redactor is not None else text

    def _current_usage() -> Usage:
        return Usage(
            steps=turn_steps,
            input_tokens=turn_input_tokens,
            output_tokens=turn_output_tokens,
            cost_usd=turn_cost_usd,
            known=usage_known,
        )

    while True:
        elapsed = max(0.0, clock() - turn_start)
        if budget.max_seconds <= 0.0 or elapsed >= budget.max_seconds:
            return Turn(
                session=session,
                stop_reason=StopReason.TIME_LIMIT,
                usage=_current_usage(),
                trajectory_path=trajectory.path,
            )

        if cost_limit_active and turn_cost_usd >= budget.max_cost_usd:
            return Turn(
                session=session,
                stop_reason=StopReason.COST_LIMIT,
                usage=_current_usage(),
                trajectory_path=trajectory.path,
            )

        if turn_steps >= budget.max_steps:
            return Turn(
                session=session,
                stop_reason=StopReason.STEP_LIMIT,
                usage=_current_usage(),
                trajectory_path=trajectory.path,
            )

        step_number = step_offset + turn_steps + 1
        prompt_messages, replaced = trim_messages_with_report(messages, max_chars=max_context_chars)
        if replaced:
            messages[:] = prompt_messages
            trajectory.write_trim(
                session=session,
                turn=turn_index,
                step=step_number,
                max_context_chars=max_context_chars,
                replaced_tool_results=replaced,
            )
        step_start = clock()

        try:
            response = client.complete(prompt_messages, TOOL_DEFINITIONS)
        except ProviderError as exc:
            step_duration = max(0.0, clock() - step_start)
            err_msg = _redact(str(exc))
            # Never replace an already-known ProviderError result with a secondary IO error.
            with contextlib.suppress(OSError):
                trajectory.write_error(
                    session=session,
                    turn=turn_index,
                    step=step_number,
                    error=err_msg,
                    duration_s=step_duration,
                )
            return Turn(
                session=session,
                stop_reason=StopReason.ERROR,
                usage=_current_usage(),
                trajectory_path=trajectory.path,
                error=err_msg,
            )

        step_in = max(0, response.input_tokens)
        step_out = max(0, response.output_tokens)
        step_cost = pricing.compute(step_in, step_out)

        turn_steps += 1
        turn_input_tokens += step_in
        turn_output_tokens += step_out
        turn_cost_usd += step_cost
        usage_known = usage_known and response.usage_known

        response_text = _redact(response.text)
        finish_reason = _redact(response.finish_reason)
        safe_tool_calls = tuple(
            ToolCall(
                id=_redact(tc.id),
                name=_redact(tc.name),
                arguments=_redact(tc.arguments),
            )
            for tc in response.tool_calls
        )

        assistant_msg: dict[str, Any] = {
            "role": "assistant",
            "content": response_text,
        }
        if safe_tool_calls:
            assistant_msg["tool_calls"] = [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {
                        "name": tc.name,
                        "arguments": tc.arguments,
                    },
                }
                for tc in safe_tool_calls
            ]
        messages.append(assistant_msg)

        tool_results: list[ToolResultRecord] = []
        for tc in safe_tool_calls:
            result_text = _redact(tools.execute(tc.name, tc.arguments))
            tool_results.append(
                ToolResultRecord(
                    tool_call_id=tc.id,
                    name=tc.name,
                    content=result_text,
                )
            )
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "content": result_text,
                }
            )

        step_duration = max(0.0, clock() - step_start)
        trajectory.write_step(
            session=session,
            turn=turn_index,
            step=step_number,
            response_text=response_text,
            finish_reason=finish_reason,
            tool_calls=safe_tool_calls,
            tool_results=tool_results,
            input_tokens=step_in,
            output_tokens=step_out,
            cost_usd=step_cost,
            duration_s=step_duration,
        )

        if not safe_tool_calls:
            return Turn(
                session=session,
                stop_reason=StopReason.DONE,
                usage=_current_usage(),
                trajectory_path=trajectory.path,
            )
