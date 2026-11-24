"""Scripted backend for deterministic tests and demos.

Applies named overlay directories of the task (such as ``oracle`` or ``planted``),
or ``noop``, one per turn: ``start`` applies the first step and each ``resume``
applies the next.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath

from harness.contracts import Budget, StopReason, Task, Turn, Usage
from harness.workspace import apply_overlay

NOOP_STEP = "noop"
_FORBIDDEN_STEP_NAMES = frozenset({"hidden", "repo"})


@dataclass
class _SessionState:
    task_root: Path
    next_index: int


def _validate_step_name(item: object) -> str:
    if not isinstance(item, str) or not item.strip():
        raise ValueError("each scripted step must be a non-empty string")
    step = item.strip()
    if (
        "/" in step
        or "\\" in step
        or ":" in step
        or "\x00" in step
        or step in {".", ".."}
        or ".." in step
        or step.endswith(".")
        or PurePosixPath(step).name != step
        or PureWindowsPath(step).name != step
        or step.lower() in _FORBIDDEN_STEP_NAMES
    ):
        raise ValueError(f"invalid scripted step: {step!r}")
    return step


def _resolve_overlay(task_root: Path, step: str) -> Path:
    validated = _validate_step_name(step)
    resolved_root = task_root.resolve()
    overlay = (resolved_root / validated).resolve()
    if overlay.parent != resolved_root or overlay.name.lower() in _FORBIDDEN_STEP_NAMES:
        raise ValueError(f"invalid scripted overlay path: {step!r}")
    return overlay


def _normalize_steps(steps: Sequence[str] | str) -> tuple[str, ...]:
    if isinstance(steps, str):
        raw_items: list[object] = [part.strip() for part in steps.split(",")]
    else:
        raw_items = list(steps)
    normalized = [_validate_step_name(item) for item in raw_items]
    if not normalized:
        raise ValueError("scripted backend requires at least one step")
    return tuple(normalized)


class ScriptedBackend:
    """Backend that applies a fixed sequence of task overlays to the workspace."""

    name: str = "scripted"

    def __init__(self, steps: Sequence[str] | str = (NOOP_STEP,)) -> None:
        self._steps: tuple[str, ...] = _normalize_steps(steps)
        self._sessions: dict[str, _SessionState] = {}

    @property
    def steps(self) -> tuple[str, ...]:
        return self._steps

    def _apply_step(
        self,
        *,
        session: str,
        step: str,
        task_root: Path,
        workspace: Path,
        out_dir: Path,
        turn_index: int,
    ) -> Turn:
        trajectory_path = out_dir / "trajectory.jsonl"
        trajectory_path.parent.mkdir(parents=True, exist_ok=True)
        entry: dict[str, object] = {
            "turn": turn_index,
            "session": session,
            "step": step,
        }

        if step != NOOP_STEP:
            try:
                overlay = _resolve_overlay(task_root, step)
            except ValueError as exc:
                entry["error"] = str(exc)
                with trajectory_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(entry) + "\n")
                return Turn(
                    session=session,
                    stop_reason=StopReason.ERROR,
                    usage=Usage(steps=1),
                    trajectory_path=trajectory_path,
                    error=str(exc),
                )
            if not overlay.is_dir():
                entry["error"] = f"overlay directory does not exist: {overlay}"
                with trajectory_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(entry) + "\n")
                return Turn(
                    session=session,
                    stop_reason=StopReason.ERROR,
                    usage=Usage(steps=1),
                    trajectory_path=trajectory_path,
                    error=f"overlay directory does not exist: {overlay}",
                )
            apply_overlay(workspace, overlay)

        with trajectory_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")

        return Turn(
            session=session,
            stop_reason=StopReason.DONE,
            usage=Usage(steps=1),
            trajectory_path=trajectory_path,
        )

    def start(self, task: Task, workspace: Path, budget: Budget, out_dir: Path) -> Turn:
        del budget  # scripted backend ignores budgets
        session = f"scripted-{uuid.uuid4().hex[:8]}"
        self._sessions[session] = _SessionState(task_root=task.root, next_index=1)
        return self._apply_step(
            session=session,
            step=self._steps[0],
            task_root=task.root,
            workspace=workspace,
            out_dir=out_dir,
            turn_index=0,
        )

    def resume(
        self,
        session: str,
        feedback: str,
        workspace: Path,
        budget: Budget,
        out_dir: Path,
    ) -> Turn:
        del feedback, budget
        state = self._sessions.get(session)
        if state is None:
            return Turn(
                session=session,
                stop_reason=StopReason.ERROR,
                usage=Usage(),
                error=f"unknown scripted session: {session!r}",
            )
        turn_index = state.next_index
        step = self._steps[turn_index] if turn_index < len(self._steps) else NOOP_STEP
        state.next_index += 1
        return self._apply_step(
            session=session,
            step=step,
            task_root=state.task_root,
            workspace=workspace,
            out_dir=out_dir,
            turn_index=turn_index,
        )


def create(*, steps: Sequence[str] | str = (NOOP_STEP,)) -> ScriptedBackend:
    """Create a ``ScriptedBackend`` instance for ``load_backend('scripted', ...)``."""
    return ScriptedBackend(steps=steps)
