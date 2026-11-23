"""Gate running ``mypy --strict`` on configured source paths."""

from __future__ import annotations

from collections.abc import Sequence

from harness.contracts import GateContext, GateResult, Status

MAX_FEEDBACK_LINES = 20
MAX_FEEDBACK_CHARS = 2_000


def _combine_output(stdout: str, stderr: str) -> str:
    if stdout and stderr:
        return f"{stdout}\n--- stderr ---\n{stderr}"
    return stdout or stderr


def _cap_feedback(lines: Sequence[str]) -> str:
    selected = list(lines[:MAX_FEEDBACK_LINES])
    text = "\n".join(selected)
    if len(text) <= MAX_FEEDBACK_CHARS:
        return text
    return text[: MAX_FEEDBACK_CHARS - 3] + "..."


def _extract_error_lines(output: str) -> list[str]:
    error_lines = [line for line in output.splitlines() if ": error:" in line]
    if error_lines:
        return error_lines
    return [line for line in output.splitlines() if line.strip() and not line.startswith("Found ")]


class TypecheckGate:
    """Run ``python -m mypy --strict <source_paths>`` against the workspace."""

    name: str = "types"

    def __init__(self, timeout_s: float = 60.0) -> None:
        self._timeout_s = timeout_s

    def run(self, ctx: GateContext) -> GateResult:
        if not ctx.task.source_paths:
            return GateResult(
                gate=self.name,
                status=Status.ERROR,
                summary="no source_paths configured",
            )

        argv = ["python", "-m", "mypy", "--strict", *ctx.task.source_paths]
        res = ctx.runner.run(argv, timeout_s=self._timeout_s)
        detail = _combine_output(res.stdout, res.stderr)

        if res.timed_out:
            return GateResult(
                gate=self.name,
                status=Status.ERROR,
                summary=f"mypy timed out after {self._timeout_s:g}s",
                detail=detail,
            )

        if res.exit_code == 0:
            return GateResult(
                gate=self.name,
                status=Status.PASS,
                summary="mypy --strict passed",
                detail=detail,
            )

        if res.exit_code == 1:
            if not res.stdout.strip() and "No module named mypy" in res.stderr:
                return GateResult(
                    gate=self.name,
                    status=Status.ERROR,
                    summary="mypy is not installed in the runner environment",
                    detail=detail,
                )
            errors = _extract_error_lines(res.stdout or res.stderr)
            count = len(errors)
            summary = f"{count} type error(s)" if count else "mypy reported type errors"
            return GateResult(
                gate=self.name,
                status=Status.FAIL,
                summary=summary,
                feedback=_cap_feedback(errors),
                detail=detail,
            )

        return GateResult(
            gate=self.name,
            status=Status.ERROR,
            summary=f"mypy exited with code {res.exit_code}",
            detail=detail,
        )
