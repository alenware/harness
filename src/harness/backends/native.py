"""Native coding-agent backend over an OpenAI-compatible chat-completions API."""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from harness.contracts import Budget, Runner, StopReason, Task, Turn, Usage
from harness.loop.agent import DEFAULT_MAX_CONTEXT_CHARS, Pricing, run_agent_turn
from harness.loop.client import ChatClient, OpenAICompatClient
from harness.loop.prompts import INITIAL_USER_PROMPT, build_system_prompt
from harness.loop.tools import ToolExecutor
from harness.loop.trajectory import (
    TRAJECTORY_FILENAME,
    TrajectoryWriter,
    reload_session_from_trajectory,
)
from harness.runners.docker import DockerRunner


def _default_runner_factory(workspace: Path) -> Runner:
    return DockerRunner(workspace, network=False)


def _parse_positive_int(value: object, *, name: str) -> int:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a positive integer, got {value!r}")
    if isinstance(value, int):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = int(value.strip())
        except ValueError as exc:
            raise ValueError(f"{name} must be a positive integer, got {value!r}") from exc
    else:
        raise ValueError(f"{name} must be a positive integer, got {value!r}")
    if parsed <= 0:
        raise ValueError(f"{name} must be > 0, got {parsed}")
    return parsed


@dataclass(slots=True)
class _SessionState:
    session: str
    task_id: str
    protected: tuple[str, ...]
    initial_budget: Budget
    messages: list[dict[str, Any]]
    started_mono: float
    used_steps: int = 0
    used_cost_usd: float = 0.0
    turn_index: int = 0


class NativeBackend:
    """Backend driving a multi-step tool loop against a ``ChatClient``."""

    name: str = "native"

    def __init__(
        self,
        *,
        client: ChatClient,
        runner_factory: Callable[[Path], Runner] | None = None,
        pricing: Pricing | None = None,
        max_context_chars: int = DEFAULT_MAX_CONTEXT_CHARS,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
        model: str | None = None,
    ) -> None:
        if max_context_chars <= 0:
            raise ValueError(f"max_context_chars must be > 0, got {max_context_chars}")
        self._client = client
        self._runner_factory: Callable[[Path], Runner] = (
            runner_factory if runner_factory is not None else _default_runner_factory
        )
        self._pricing = pricing if pricing is not None else Pricing.from_env()
        self._max_context_chars = max_context_chars
        self._clock = clock
        self._wall_clock = wall_clock
        self._model = model if model is not None else str(getattr(client, "model", ""))
        sanitize_fn = getattr(client, "sanitize_text", None)
        self._redactor: Callable[[str], str] | None = sanitize_fn if callable(sanitize_fn) else None
        self._sessions: dict[str, _SessionState] = {}

    @property
    def model(self) -> str:
        return self._model

    @property
    def runner_factory(self) -> Callable[[Path], Runner]:
        return self._runner_factory

    def __repr__(self) -> str:
        return (
            f"NativeBackend(model={self._model!r}, pricing_configured={self._pricing.configured})"
        )

    def start(self, task: Task, workspace: Path, budget: Budget, out_dir: Path) -> Turn:
        # Read only instruction, protected rules, and id; never touch task.root or hidden_dir.
        task_id = task.id
        instruction = task.instruction
        protected = tuple(task.protected)

        session = f"native-{uuid.uuid4().hex[:12]}"
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": build_system_prompt(instruction, protected)},
            {"role": "user", "content": INITIAL_USER_PROMPT},
        ]

        started_mono = self._clock()
        started_wall = self._wall_clock()
        out_dir.mkdir(parents=True, exist_ok=True)
        trajectory = TrajectoryWriter(out_dir / TRAJECTORY_FILENAME, redactor=self._redactor)
        trajectory.write_header(
            session=session,
            task_id=task_id,
            model=self._model,
            limits=budget,
            pricing_configured=self._pricing.configured,
            cost_limit_applied=self._pricing.configured and budget.max_cost_usd > 0.0,
            protected=protected,
            initial_messages=messages,
            started_wall=started_wall,
        )

        state = _SessionState(
            session=session,
            task_id=task_id,
            protected=protected,
            initial_budget=budget,
            messages=messages,
            started_mono=started_mono,
            used_steps=0,
            used_cost_usd=0.0,
            turn_index=0,
        )
        self._sessions[session] = state

        tools = ToolExecutor(
            workspace,
            protected=protected,
            runner=self._runner_factory(workspace),
        )
        turn = run_agent_turn(
            client=self._client,
            tools=tools,
            messages=state.messages,
            budget=budget,
            trajectory=trajectory,
            session=session,
            turn_index=state.turn_index,
            step_offset=state.used_steps,
            pricing=self._pricing,
            max_context_chars=self._max_context_chars,
            clock=self._clock,
            redactor=self._redactor,
        )
        state.used_steps += turn.usage.steps
        state.used_cost_usd += turn.usage.cost_usd
        state.turn_index += 1
        return turn

    def _load_or_get_session(self, session: str, out_dir: Path) -> _SessionState | None:
        state = self._sessions.get(session)
        if state is not None:
            return state
        reloaded = reload_session_from_trajectory(out_dir / TRAJECTORY_FILENAME, session)
        if reloaded is None:
            return None
        now = self._clock()
        if reloaded.started_wall is not None:
            wall_elapsed = max(0.0, self._wall_clock() - reloaded.started_wall)
        else:
            wall_elapsed = reloaded.wall_elapsed_s
        elapsed = max(reloaded.used_duration_s, wall_elapsed)
        state = _SessionState(
            session=reloaded.session,
            task_id=reloaded.task_id,
            protected=reloaded.protected,
            initial_budget=reloaded.initial_budget,
            messages=reloaded.messages,
            started_mono=now - elapsed,
            used_steps=reloaded.used_steps,
            used_cost_usd=reloaded.used_cost_usd,
            turn_index=reloaded.next_turn_index,
        )
        self._sessions[session] = state
        return state

    def _compute_resume_budget(self, state: _SessionState, budget: Budget) -> tuple[Budget, bool]:
        """Combine remaining session budget and caller budget without double-counting."""
        elapsed_total = max(0.0, self._clock() - state.started_mono)
        rem_seconds = max(0.0, state.initial_budget.max_seconds - elapsed_total)
        eff_seconds = min(budget.max_seconds, rem_seconds)

        rem_steps = max(0, state.initial_budget.max_steps - state.used_steps)
        eff_steps = min(budget.max_steps, rem_steps)

        cost_exhausted = False
        eff_cost = budget.max_cost_usd
        if self._pricing.configured and state.initial_budget.max_cost_usd > 0.0:
            rem_cost = max(0.0, state.initial_budget.max_cost_usd - state.used_cost_usd)
            if rem_cost <= 0.0:
                cost_exhausted = True
                eff_cost = 0.0
            elif budget.max_cost_usd > 0.0:
                eff_cost = min(budget.max_cost_usd, rem_cost)
            else:
                eff_cost = rem_cost

        effective = Budget(
            max_steps=eff_steps,
            max_seconds=eff_seconds,
            max_cost_usd=eff_cost,
            max_gate_rounds=budget.max_gate_rounds,
        )
        return effective, cost_exhausted

    def resume(
        self,
        session: str,
        feedback: str,
        workspace: Path,
        budget: Budget,
        out_dir: Path,
    ) -> Turn:
        state = self._load_or_get_session(session, out_dir)
        if state is None:
            return Turn(
                session=session,
                stop_reason=StopReason.ERROR,
                usage=Usage(),
                error=f"unknown native session: {session!r}",
            )

        trajectory = TrajectoryWriter(out_dir / TRAJECTORY_FILENAME, redactor=self._redactor)
        effective_budget, cost_exhausted = self._compute_resume_budget(state, budget)

        safe_feedback = self._redactor(feedback) if self._redactor is not None else feedback
        state.messages.append({"role": "user", "content": safe_feedback})
        trajectory.write_resume(
            session=session,
            turn=state.turn_index,
            feedback=safe_feedback,
            limits=effective_budget,
        )

        if effective_budget.max_seconds <= 0.0:
            state.turn_index += 1
            return Turn(
                session=session,
                stop_reason=StopReason.TIME_LIMIT,
                usage=Usage(),
                trajectory_path=trajectory.path,
            )
        if cost_exhausted:
            state.turn_index += 1
            return Turn(
                session=session,
                stop_reason=StopReason.COST_LIMIT,
                usage=Usage(),
                trajectory_path=trajectory.path,
            )
        if effective_budget.max_steps <= 0:
            state.turn_index += 1
            return Turn(
                session=session,
                stop_reason=StopReason.STEP_LIMIT,
                usage=Usage(),
                trajectory_path=trajectory.path,
            )

        tools = ToolExecutor(
            workspace,
            protected=state.protected,
            runner=self._runner_factory(workspace),
        )
        turn = run_agent_turn(
            client=self._client,
            tools=tools,
            messages=state.messages,
            budget=effective_budget,
            trajectory=trajectory,
            session=session,
            turn_index=state.turn_index,
            step_offset=state.used_steps,
            pricing=self._pricing,
            max_context_chars=self._max_context_chars,
            clock=self._clock,
            redactor=self._redactor,
        )
        state.used_steps += turn.usage.steps
        state.used_cost_usd += turn.usage.cost_usd
        state.turn_index += 1
        return turn


def create(
    runner_factory: Callable[[Path], Runner] | None = None,
    client: ChatClient | None = None,
    **options: Any,
) -> NativeBackend:
    """Create a ``NativeBackend`` instance for ``load_backend('native', ...)``."""
    remaining = dict(options)
    raw_pricing = remaining.pop("pricing", None)
    raw_max_context = remaining.pop("max_context_chars", DEFAULT_MAX_CONTEXT_CHARS)
    raw_clock = remaining.pop("clock", time.monotonic)
    raw_wall_clock = remaining.pop("wall_clock", time.time)
    raw_model = remaining.pop("model", None)

    if remaining:
        unknown = ", ".join(sorted(remaining))
        raise ValueError(f"Unknown option(s) for native backend: {unknown}")

    if raw_pricing is not None and not isinstance(raw_pricing, Pricing):
        raise ValueError(f"pricing must be a Pricing instance, got {type(raw_pricing).__name__}")
    if not callable(raw_clock):
        raise ValueError("clock must be callable")
    if not callable(raw_wall_clock):
        raise ValueError("wall_clock must be callable")
    if raw_model is not None and not isinstance(raw_model, str):
        raise ValueError("model must be a string")

    max_context_chars = _parse_positive_int(raw_max_context, name="max_context_chars")
    resolved_client: ChatClient = client if client is not None else OpenAICompatClient.from_env()
    return NativeBackend(
        client=resolved_client,
        runner_factory=runner_factory,
        pricing=raw_pricing,
        max_context_chars=max_context_chars,
        clock=raw_clock,
        wall_clock=raw_wall_clock,
        model=raw_model,
    )
