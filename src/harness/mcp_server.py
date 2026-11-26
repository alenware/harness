"""Stdio MCP server exposing visible workspace gates for interactive use.

Disabled during automated evaluation trials (the trial loop runs hidden gates
externally). This server NEVER reads ``hidden/`` directories: it runs only
``protected`` (when ``HARNESS_TASK`` points to a task), ``types``, and visible
``tests/`` with pytest.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Sequence
from pathlib import Path

from mcp.server import MCPServer

from harness.contracts import GateContext, GateResult, Runner, Status, Task, Verdict
from harness.gates.protected import ProtectedGate
from harness.gates.typecheck import TypecheckGate
from harness.runners.local import LocalRunner
from harness.tasks import TaskError, load_task

ALL_VISIBLE_GATES_OK = "all visible gates pass"
_MAX_FEEDBACK_LINES = 20
_MAX_FEEDBACK_CHARS = 2_000
_SUMMARY_HEADER_RE = re.compile(r"^=+\s*short test summary info\s*=+$")
_PASSED_COUNT_RE = re.compile(r"\b(\d+)\s+passed\b")


def _combine_output(stdout: str, stderr: str) -> str:
    if stdout and stderr:
        return f"{stdout}\n--- stderr ---\n{stderr}"
    return stdout or stderr


def _cap_feedback(lines: Sequence[str]) -> str:
    selected = list(lines[:_MAX_FEEDBACK_LINES])
    text = "\n".join(selected)
    if len(text) <= _MAX_FEEDBACK_CHARS:
        return text
    return text[: _MAX_FEEDBACK_CHARS - 3] + "..."


def _extract_failed_lines(stdout: str) -> list[str]:
    all_lines = stdout.splitlines()
    start_idx = 0
    for idx, line in enumerate(all_lines):
        if _SUMMARY_HEADER_RE.match(line.strip()):
            start_idx = idx + 1
            break
    return [line for line in all_lines[start_idx:] if line.startswith("FAILED ")]


def _resolve_task_dir(task_path: Path) -> Path:
    resolved = task_path.resolve()
    if resolved.is_file() and resolved.name == "task.toml":
        return resolved.parent
    return resolved


def _run_visible_tests(ctx: GateContext, *, timeout_s: float = 60.0) -> GateResult:
    tests_dir = ctx.workspace / "tests"
    if not tests_dir.is_dir():
        return GateResult(
            gate="tests",
            status=Status.PASS,
            summary="no visible tests directory",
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
        "tests",
    ]
    res = ctx.runner.run(argv, timeout_s=timeout_s)
    detail = _combine_output(res.stdout, res.stderr)

    if res.timed_out:
        return GateResult(
            gate="tests",
            status=Status.ERROR,
            summary=f"visible tests timed out after {timeout_s:g}s",
            detail=detail,
        )

    if res.exit_code == 0:
        match = _PASSED_COUNT_RE.search(res.stdout)
        summary = f"{match.group(1)} visible test(s) passed" if match else "visible tests passed"
        return GateResult(
            gate="tests",
            status=Status.PASS,
            summary=summary,
            detail=detail,
        )

    if res.exit_code == 1:
        failed_lines = _extract_failed_lines(res.stdout)
        count = len(failed_lines)
        summary = f"{count} visible test(s) failed" if count else "visible tests failed"
        feedback = (
            _cap_feedback(failed_lines)
            if failed_lines
            else _cap_feedback(
                [line for line in (res.stdout or res.stderr).splitlines() if line.strip()]
            )
        )
        return GateResult(
            gate="tests",
            status=Status.FAIL,
            summary=summary,
            feedback=feedback,
            detail=detail,
        )

    if res.exit_code == 5:
        return GateResult(
            gate="tests",
            status=Status.PASS,
            summary="no visible tests collected",
            detail=detail,
        )

    return GateResult(
        gate="tests",
        status=Status.ERROR,
        summary=f"pytest exited with code {res.exit_code}",
        detail=detail,
    )


def run_visible_gates(
    workspace: Path,
    *,
    task_path: Path | None = None,
    runner: Runner | None = None,
) -> Verdict:
    """Run visible gates on ``workspace`` without ever reading ``hidden/``."""
    ws = workspace.resolve()
    if not ws.is_dir():
        return Verdict(
            results=(
                GateResult(
                    gate="workspace",
                    status=Status.ERROR,
                    summary=f"workspace directory does not exist: {ws}",
                ),
            )
        )

    effective_task_path = task_path
    if effective_task_path is None:
        env_task = os.environ.get("HARNESS_TASK", "").strip()
        if env_task:
            effective_task_path = Path(env_task)

    loaded_task: Task | None = None
    if effective_task_path is not None:
        try:
            loaded_task = load_task(_resolve_task_dir(effective_task_path))
        except (TaskError, OSError) as exc:
            return Verdict(
                results=(
                    GateResult(
                        gate="protected",
                        status=Status.ERROR,
                        summary=f"failed to load HARNESS_TASK: {exc}",
                    ),
                )
            )

    if loaded_task is not None:
        task = loaded_task
    else:
        source_paths = ("src",) if (ws / "src").is_dir() else (".",)
        task = Task(id=ws.name or "workspace", root=ws, instruction="", source_paths=source_paths)

    active_runner: Runner = runner if runner is not None else LocalRunner(ws)
    ctx = GateContext(task=task, workspace=ws, runner=active_runner)

    results: list[GateResult] = []
    if loaded_task is not None:
        protected_res = ProtectedGate().run(ctx)
        results.append(protected_res)
        if not protected_res.passed:
            return Verdict(results=tuple(results))

    types_res = TypecheckGate().run(ctx)
    results.append(types_res)
    if not types_res.passed:
        return Verdict(results=tuple(results))

    tests_res = _run_visible_tests(ctx)
    results.append(tests_res)
    return Verdict(results=tuple(results))


def format_visible_verdict(verdict: Verdict) -> str:
    """Format a visible-gates ``Verdict`` as tool output."""
    if verdict.passed:
        return ALL_VISIBLE_GATES_OK
    return verdict.feedback()


def create_server(
    workspace: Path | None = None,
    *,
    task_path: Path | None = None,
    runner_factory: Callable[[Path], Runner] | None = None,
) -> MCPServer:
    """Create the MCP server exposing the single ``run_gates`` tool."""
    server = MCPServer("harness-gates")

    @server.tool(
        name="run_gates",
        description=(
            "Run visible verification gates (protected files when HARNESS_TASK is set, "
            "mypy --strict type checking, and visible pytest tests) on the workspace."
        ),
    )
    def run_gates() -> str:
        ws = (workspace if workspace is not None else Path.cwd()).resolve()
        runner = runner_factory(ws) if runner_factory is not None else None
        verdict = run_visible_gates(ws, task_path=task_path, runner=runner)
        return format_visible_verdict(verdict)

    return server


def main() -> None:  # pragma: no cover - stdio entrypoint
    """Run the harness visible-gates MCP server over stdio."""
    create_server().run(transport="stdio")


if __name__ == "__main__":  # pragma: no cover
    main()
