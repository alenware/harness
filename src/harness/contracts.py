"""Shared types every phase builds against.

Guarded file. Different models implement different phases, so these interfaces
are the only thing they have in common. Do not change them inside a phase PR.
A change needs its own PR with the `human-approved` label (see AGENTS.md).

Data flow:

    Task -> Backend.start -> workspace changed -> Gates -> Verdict
              ^                                            |
              +---- Backend.resume(feedback) <-- failed ---+
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Protocol, runtime_checkable

# --------------------------------------------------------------------------- commands


@dataclass(frozen=True, slots=True)
class CommandResult:
    """Outcome of one command run by a Runner."""

    argv: tuple[str, ...]
    exit_code: int
    stdout: str
    stderr: str
    duration_s: float
    timed_out: bool = False


@runtime_checkable
class Runner(Protocol):
    """Runs commands against one workspace directory.

    A Runner is bound to a workspace when it is created. `cwd` is relative to the
    workspace root and must stay inside it. A timeout is reported with
    `timed_out=True`, never raised. Implementations: LocalRunner (host process,
    for tests) and DockerRunner (container, no network, resource limits).
    """

    def run(
        self,
        argv: Sequence[str],
        *,
        cwd: str = ".",
        timeout_s: float = 60.0,
        env: Mapping[str, str] | None = None,
    ) -> CommandResult: ...


# ------------------------------------------------------------------------------ tasks


@dataclass(frozen=True, slots=True)
class Budget:
    """Limits for one trial. A value of 0 for cost means "no cost limit"."""

    max_steps: int = 40
    max_seconds: float = 600.0
    max_cost_usd: float = 0.0
    max_gate_rounds: int = 3


@dataclass(frozen=True, slots=True)
class Task:
    """One task loaded from `tasks/<id>/` (layout in docs/ARCHITECTURE.md)."""

    id: str
    root: Path
    instruction: str
    protected: tuple[str, ...] = ()
    source_paths: tuple[str, ...] = ("src",)
    gate_order: tuple[str, ...] = ("protected", "tests", "types", "properties", "fuzz")
    property_examples: int = 200
    property_seed: int = 0
    fuzz_runs: int = 200_000
    fuzz_max_seconds: float = 30.0
    fuzz_seed: int = 1
    planted_fails_at: str | None = None
    budget: Budget = field(default_factory=Budget)

    @property
    def repo_dir(self) -> Path:
        """Starting files. The agent's workspace is a copy of this directory."""
        return self.root / "repo"

    @property
    def oracle_dir(self) -> Path:
        """Reference solution, as files laid over a copy of `repo_dir`."""
        return self.root / "oracle"

    @property
    def planted_dir(self) -> Path:
        """Solution with a planted bug that passes the tests gate and fails a later one."""
        return self.root / "planted"

    @property
    def hidden_dir(self) -> Path:
        """Hidden verification. Never copied into the workspace while the agent runs."""
        return self.root / "hidden"


# ------------------------------------------------------------------------------ gates


class Status(StrEnum):
    PASS = "pass"  # noqa: S105 - not a password
    FAIL = "fail"  # the submission is wrong
    ERROR = "error"  # the harness could not judge (infrastructure), not the agent's fault


@dataclass(frozen=True, slots=True)
class GateResult:
    """What one gate decided.

    `summary`, `feedback` and `counterexample` are shown to the agent and must
    never contain the source of hidden tests. `detail` holds full logs and is
    only written to disk for the human.
    """

    gate: str
    status: Status
    summary: str
    feedback: str = ""
    counterexample: str | None = None
    duration_s: float = 0.0
    detail: str = ""

    @property
    def passed(self) -> bool:
        return self.status is Status.PASS


@dataclass(frozen=True, slots=True)
class GateContext:
    """Everything a gate may use."""

    task: Task
    workspace: Path
    runner: Runner


@runtime_checkable
class Gate(Protocol):
    """A deterministic check of a workspace. Must not raise for a wrong submission."""

    name: str

    def run(self, ctx: GateContext) -> GateResult: ...


@dataclass(frozen=True, slots=True)
class Verdict:
    """Results of the gates that ran, in order. Gates stop at the first non-pass."""

    results: tuple[GateResult, ...]

    @property
    def passed(self) -> bool:
        return bool(self.results) and all(r.passed for r in self.results)

    @property
    def infra_error(self) -> bool:
        return any(r.status is Status.ERROR for r in self.results)

    @property
    def first_failure(self) -> GateResult | None:
        return next((r for r in self.results if not r.passed), None)

    def feedback(self) -> str:
        """Text sent back to the agent. Empty when everything passed."""
        failure = self.first_failure
        if failure is None:
            return ""
        parts = [f"Gate `{failure.gate}` did not pass: {failure.summary}"]
        if failure.counterexample:
            parts.append(f"Counterexample:\n{failure.counterexample}")
        if failure.feedback:
            parts.append(failure.feedback)
        return "\n\n".join(parts)


# --------------------------------------------------------------------------- backends


class StopReason(StrEnum):
    DONE = "done"  # the agent said it finished
    STEP_LIMIT = "step_limit"
    TIME_LIMIT = "time_limit"
    COST_LIMIT = "cost_limit"
    ERROR = "error"  # backend or provider failure, see Turn.error


@dataclass(frozen=True, slots=True)
class Usage:
    steps: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    known: bool = True  # False when the backend could not report tokens or cost

    def __add__(self, other: Usage) -> Usage:
        return Usage(
            steps=self.steps + other.steps,
            input_tokens=self.input_tokens + other.input_tokens,
            output_tokens=self.output_tokens + other.output_tokens,
            cost_usd=self.cost_usd + other.cost_usd,
            known=self.known and other.known,
        )


@dataclass(frozen=True, slots=True)
class Turn:
    """One uninterrupted stretch of agent work, from a prompt until it stops."""

    session: str  # opaque id; pass it to Backend.resume
    stop_reason: StopReason
    usage: Usage = field(default_factory=Usage)
    trajectory_path: Path | None = None
    error: str = ""


@runtime_checkable
class Backend(Protocol):
    """Something that edits a workspace to solve a task.

    A backend never runs the hidden gates and never sees `Task.hidden_dir`.
    The gate loop around it lives in `harness.trial` and is the same for every
    backend, which is what makes the comparison between backends fair.
    """

    name: str

    def start(self, task: Task, workspace: Path, budget: Budget, out_dir: Path) -> Turn: ...

    def resume(
        self, session: str, feedback: str, workspace: Path, budget: Budget, out_dir: Path
    ) -> Turn: ...


# ---------------------------------------------------------------------------- records


class Outcome(StrEnum):
    RESOLVED = "resolved"  # all gates passed
    FAILED = "failed"  # gates still failing after the last allowed round
    BUDGET = "budget"  # stopped by a step, time or cost limit and gates failing
    INFRA_ERROR = "infra_error"  # excluded from success rates, reported separately


@dataclass(frozen=True, slots=True)
class RunRecord:
    """One trial: one task, one backend, one attempt."""

    task_id: str
    backend: str
    model: str
    trial: int
    outcome: Outcome
    round_verdicts: tuple[Verdict, ...]  # one per gate round, first round first
    usage: Usage
    duration_s: float
    out_dir: Path

    @property
    def rounds(self) -> int:
        return len(self.round_verdicts)

    @property
    def first_failed_gate(self) -> str | None:
        """Gate that stopped the first submission, or None if it passed first time."""
        if not self.round_verdicts:
            return None
        failure = self.round_verdicts[0].first_failure
        return failure.gate if failure else None
