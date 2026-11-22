"""Gate running hidden pytest suites without leaking test source."""

from __future__ import annotations

import re
from collections.abc import Sequence

from harness.contracts import GateContext, GateResult, Status
from harness.workspace import hidden_copy

HIDDEN_TESTS_NAME = "hidden_tests"
HIDDEN_TESTS_REL = f".harness/{HIDDEN_TESTS_NAME}"
MAX_FEEDBACK_LINES = 20
MAX_FEEDBACK_CHARS = 2_000

_SUMMARY_HEADER_RE = re.compile(r"^=+\s*short test summary info\s*=+$")
_PASSED_COUNT_RE = re.compile(r"\b(\d+)\s+passed\b")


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


def _extract_failed_lines(stdout: str) -> list[str]:
    all_lines = stdout.splitlines()
    start_idx = 0
    for idx, line in enumerate(all_lines):
        if _SUMMARY_HEADER_RE.match(line.strip()):
            start_idx = idx + 1
            break

    failed: list[str] = []
    for line in all_lines[start_idx:]:
        if line.startswith("FAILED "):
            cleaned = line.replace(f"{HIDDEN_TESTS_REL}/", "", 1).replace(
                f".harness\\{HIDDEN_TESTS_NAME}\\", "", 1
            )
            failed.append(cleaned)
    return failed


class HiddenTestsGate:
    """Run ``task.hidden_dir / 'tests'`` via pytest and return sanitized failure lines."""

    name: str = "tests"

    def __init__(self, timeout_s: float = 60.0) -> None:
        self._timeout_s = timeout_s

    def run(self, ctx: GateContext) -> GateResult:
        hidden_tests_dir = ctx.task.hidden_dir / "tests"
        if not hidden_tests_dir.is_dir():
            return GateResult(
                gate=self.name,
                status=Status.ERROR,
                summary=f"missing hidden tests directory: {hidden_tests_dir}",
            )

        argv = [
            "python",
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            "--tb=short",
            "-rf",
            HIDDEN_TESTS_REL,
        ]
        with hidden_copy(hidden_tests_dir, ctx.workspace, HIDDEN_TESTS_NAME):
            res = ctx.runner.run(argv, timeout_s=self._timeout_s)

        detail = _combine_output(res.stdout, res.stderr)

        if res.timed_out:
            return GateResult(
                gate=self.name,
                status=Status.ERROR,
                summary=f"hidden tests timed out after {self._timeout_s:g}s",
                detail=detail,
            )

        if res.exit_code == 0:
            match = _PASSED_COUNT_RE.search(res.stdout)
            summary = f"{match.group(1)} hidden test(s) passed" if match else "hidden tests passed"
            return GateResult(
                gate=self.name,
                status=Status.PASS,
                summary=summary,
                detail=detail,
            )

        if res.exit_code == 1:
            failed_lines = _extract_failed_lines(res.stdout)
            count = len(failed_lines)
            summary = f"{count} hidden test(s) failed" if count else "hidden tests failed"
            return GateResult(
                gate=self.name,
                status=Status.FAIL,
                summary=summary,
                feedback=_cap_feedback(failed_lines),
                detail=detail,
            )

        if res.exit_code == 5:
            return GateResult(
                gate=self.name,
                status=Status.ERROR,
                summary="no hidden tests collected (pytest exit 5)",
                detail=detail,
            )

        return GateResult(
            gate=self.name,
            status=Status.ERROR,
            summary=f"pytest exited with code {res.exit_code}",
            detail=detail,
        )
