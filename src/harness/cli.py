"""Command line entry point.

Each phase adds its subcommands here (see docs/phases/). Exit codes are part of
the contract: 0 success, 1 the checked thing failed, 2 usage or infrastructure error.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from harness import __version__
from harness.contracts import GateContext, Verdict
from harness.gates.pipeline import REGISTRY, build_gates, run_gates
from harness.runners.local import LocalRunner
from harness.tasks import KNOWN_GATES, TaskError, load_task

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_ERROR = 2


def _verdict_to_dict(verdict: Verdict) -> dict[str, object]:
    return {
        "passed": verdict.passed,
        "infra_error": verdict.infra_error,
        "feedback": verdict.feedback(),
        "results": [
            {
                "gate": res.gate,
                "status": res.status.value,
                "summary": res.summary,
                "feedback": res.feedback,
                "counterexample": res.counterexample,
                "duration_s": res.duration_s,
                "detail": res.detail,
            }
            for res in verdict.results
        ],
    }


def _cmd_gate(args: argparse.Namespace) -> int:
    workspace = Path(args.workspace)
    task_dir = Path(args.task)
    as_json = bool(args.as_json)

    if not workspace.is_dir():
        print(f"error: workspace directory does not exist: {workspace}", file=sys.stderr)
        return EXIT_ERROR

    try:
        task = load_task(task_dir)
    except (TaskError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR

    if args.only is not None:
        requested = [name.strip() for name in str(args.only).split(",") if name.strip()]
        if not requested:
            print("error: --only must name at least one gate", file=sys.stderr)
            return EXIT_ERROR
        unknown_req = [name for name in requested if name not in KNOWN_GATES]
        if unknown_req:
            print(
                f"error: unknown gate(s) in --only: {', '.join(unknown_req)}",
                file=sys.stderr,
            )
            return EXIT_ERROR
        # A known gate that a later phase registers (properties, fuzz) is skipped with
        # a note, whether it comes from --only or from the task's gate order.
        requested_set = {name for name in requested if name in REGISTRY}
        selected_order: list[str] = []
        note_stream = sys.stderr if as_json else sys.stdout
        skipped: list[str] = []
        for name in (*requested, *task.gate_order):
            if name not in REGISTRY and name not in skipped:
                skipped.append(name)
                print(f"note: skipping unregistered gate '{name}'", file=note_stream)
        for name in task.gate_order:
            if name in requested_set:
                selected_order.append(name)
        if not selected_order:
            print("error: no task gates matched --only", file=sys.stderr)
            return EXIT_ERROR
        task = dataclasses.replace(task, gate_order=tuple(selected_order))

    try:
        gates = build_gates(task)
    except KeyError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR

    if not gates:
        print("error: task configures no gates", file=sys.stderr)
        return EXIT_ERROR

    runner = LocalRunner(workspace)
    ctx = GateContext(task=task, workspace=workspace, runner=runner)
    verdict = run_gates(ctx, gates)

    if as_json:
        print(json.dumps(_verdict_to_dict(verdict), indent=2))
    else:
        for res in verdict.results:
            print(f"{res.status.value.upper()} {res.gate} {res.duration_s:.1f}s {res.summary}")
        feedback = verdict.feedback()
        if feedback:
            print()
            print(feedback)

    if verdict.passed:
        return EXIT_OK
    if verdict.infra_error:
        return EXIT_ERROR
    return EXIT_FAILED


def _register_gate_subcommand(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    gate = subparsers.add_parser(
        "gate",
        help="Run verification gates against a workspace.",
    )
    gate.add_argument("workspace", type=Path, help="Path to the workspace directory.")
    gate.add_argument("--task", type=Path, required=True, help="Path to the task directory.")
    gate.add_argument(
        "--runner",
        choices=("local",),
        default="local",
        help="Runner backend to execute commands (default: local).",
    )
    gate.add_argument(
        "--only",
        default=None,
        help="Comma-separated list of registered gates to run.",
    )
    gate.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Print the verdict as JSON, including full detail logs.",
    )
    gate.set_defaults(func=_cmd_gate)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="harness",
        description="Run coding agents against tasks and judge the result with gates.",
    )
    parser.add_argument("--version", action="version", version=f"harness {__version__}")
    subparsers = parser.add_subparsers(dest="command", metavar="<command>")
    _register_gate_subcommand(subparsers)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return EXIT_ERROR
    handler: Callable[[argparse.Namespace], int] = args.func
    return handler(args)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
