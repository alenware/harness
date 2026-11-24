"""Command line entry point.

Each phase adds its subcommands here (see docs/phases/). Exit codes are part of
the contract: 0 success, 1 the checked thing failed, 2 usage or infrastructure error.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import sys
import uuid
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path

from harness import __version__
from harness.backends import BackendError, load_backend
from harness.contracts import GateContext, Outcome, Runner, Verdict
from harness.gates.pipeline import REGISTRY, build_gates, run_gates
from harness.image import (
    build_image,
    check_image,
    default_docker_context,
    docker_available,
    image_exists,
    image_name,
)
from harness.runners.docker import DockerRunner
from harness.runners.local import LocalRunner
from harness.tasks import KNOWN_GATES, TaskError, load_task
from harness.trial import run_trial
from harness.validate import discover_tasks, validate_task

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

    runner: Runner = DockerRunner(workspace) if args.runner == "docker" else LocalRunner(workspace)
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
        choices=("local", "docker"),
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


def _cmd_image_build(args: argparse.Namespace) -> int:
    name: str = args.image or image_name()
    context: Path = Path(args.context) if args.context else default_docker_context()
    if not (context / "Dockerfile").is_file():
        print(f"Dockerfile not found in {context}", file=sys.stderr)
        return EXIT_ERROR
    if not docker_available():
        print("Docker is not installed or the Docker daemon is not running.", file=sys.stderr)
        return EXIT_ERROR
    result = build_image(name, context)
    if result.timed_out or result.exit_code != 0:
        detail = result.stderr.strip() or result.stdout.strip() or f"exit code {result.exit_code}"
        print(f"Failed to build image {name!r}: {detail}", file=sys.stderr)
        return EXIT_ERROR
    print(name)
    return EXIT_OK


def _cmd_image_check(args: argparse.Namespace) -> int:
    name: str = args.image or image_name()
    if not docker_available():
        print("Docker is not installed or the Docker daemon is not running.", file=sys.stderr)
        return EXIT_ERROR
    if not image_exists(name):
        print(
            f"Docker image {name!r} not found. Run `harness image build`.",
            file=sys.stderr,
        )
        return EXIT_ERROR
    result = check_image(name)
    if result.timed_out or result.exit_code != 0:
        detail = result.stderr.strip() or result.stdout.strip() or f"exit code {result.exit_code}"
        print(f"Image check failed for {name!r}: {detail}", file=sys.stderr)
        return EXIT_ERROR
    print(result.stdout.rstrip())
    return EXIT_OK


def _register_image_parser(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    image_parser = subparsers.add_parser(
        "image",
        help="Build and check the gates Docker image.",
    )
    image_sub = image_parser.add_subparsers(dest="image_command", metavar="<subcommand>")

    build_parser_cmd = image_sub.add_parser("build", help="Build the gates Docker image.")
    build_parser_cmd.add_argument(
        "--image",
        default=None,
        help="Image name/tag (defaults to HARNESS_IMAGE or harness-gates:local).",
    )
    build_parser_cmd.add_argument(
        "--context",
        default=None,
        help="Path to the Docker build context directory (defaults to docker/).",
    )
    build_parser_cmd.set_defaults(func=_cmd_image_build)

    check_parser_cmd = image_sub.add_parser(
        "check",
        help="Check that required verification tools work inside the image.",
    )
    check_parser_cmd.add_argument(
        "--image",
        default=None,
        help="Image name/tag (defaults to HARNESS_IMAGE or harness-gates:local).",
    )
    check_parser_cmd.set_defaults(func=_cmd_image_check)

    def _image_help(_args: argparse.Namespace) -> int:
        image_parser.print_help()
        return EXIT_ERROR

    image_parser.set_defaults(func=_image_help)


def _runner_factory(name: str) -> Callable[[Path], Runner]:
    if name == "docker":
        return DockerRunner
    return LocalRunner


def _parse_key_value_options(raw_options: Sequence[str]) -> dict[str, str]:
    parsed: dict[str, str] = {}
    for item in raw_options:
        if "=" not in item:
            raise ValueError(f"invalid --option {item!r}: expected key=value")
        key, value = item.split("=", 1)
        key = key.strip()
        if not key:
            raise ValueError(f"invalid --option {item!r}: empty key")
        parsed[key] = value
    return parsed


def _format_cli_error(exc: Exception) -> str:
    text = " ".join(line.strip() for line in str(exc).splitlines() if line.strip())
    if not text:
        return type(exc).__name__
    return f"{type(exc).__name__}: {text}"


def _cmd_tasks_list(args: argparse.Namespace) -> int:
    tasks_dir = Path(args.tasks_dir)
    if not tasks_dir.is_dir():
        print(f"error: tasks directory does not exist: {tasks_dir}", file=sys.stderr)
        return EXIT_ERROR
    try:
        task_dirs = discover_tasks(tasks_dir)
    except Exception as exc:
        print(f"error: {_format_cli_error(exc)}", file=sys.stderr)
        return EXIT_ERROR
    for task_dir in task_dirs:
        try:
            task = load_task(task_dir)
        except (TaskError, OSError) as exc:
            print(f"error: {_format_cli_error(exc)}", file=sys.stderr)
            return EXIT_ERROR
        gates = ",".join(task.gate_order)
        print(f"{task.id}\t{gates}\t{task_dir}")
    return EXIT_OK


def _cmd_tasks_validate(args: argparse.Namespace) -> int:
    validate_all = bool(args.all)
    task_dir: Path | None = args.task_dir
    if validate_all and task_dir is not None:
        print("error: pass either <task_dir> or --all, not both", file=sys.stderr)
        return EXIT_ERROR
    if not validate_all and task_dir is None:
        print("error: specify <task_dir> or --all", file=sys.stderr)
        return EXIT_ERROR

    if validate_all:
        tasks_dir = Path(args.tasks_dir)
        if not tasks_dir.is_dir():
            print(f"error: tasks directory does not exist: {tasks_dir}", file=sys.stderr)
            return EXIT_ERROR
        try:
            targets = discover_tasks(tasks_dir)
        except Exception as exc:
            print(f"error: {_format_cli_error(exc)}", file=sys.stderr)
            return EXIT_ERROR
        if not targets:
            print(f"error: no tasks found under {tasks_dir}", file=sys.stderr)
            return EXIT_ERROR
    else:
        if task_dir is None:
            print("error: specify <task_dir> or --all", file=sys.stderr)
            return EXIT_ERROR
        targets = [task_dir]

    tasks = []
    for target in targets:
        try:
            tasks.append(load_task(target))
        except Exception as exc:
            print(f"error: {_format_cli_error(exc)}", file=sys.stderr)
            return EXIT_ERROR

    factory = _runner_factory(str(args.runner))
    any_invalid = False
    any_infra_error = False

    for task in tasks:
        try:
            report = validate_task(task, factory)
        except Exception as exc:
            print(f"error: {_format_cli_error(exc)}", file=sys.stderr)
            return EXIT_ERROR
        status = "VALID" if report.valid else ("ERROR" if report.infra_error else "INVALID")
        print(f"{status} {report.task_id}")
        for check in report.checks:
            mark = "PASS" if check.passed else ("ERROR" if check.infra_error else "FAIL")
            print(f"  {mark} {check.name}: {check.reason}")
        if report.infra_error:
            any_infra_error = True
        elif not report.valid:
            any_invalid = True

    if any_infra_error:
        return EXIT_ERROR
    if any_invalid:
        return EXIT_FAILED
    return EXIT_OK


def _register_tasks_subcommand(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    tasks_parser = subparsers.add_parser(
        "tasks",
        help="List and validate tasks.",
    )
    tasks_sub = tasks_parser.add_subparsers(dest="tasks_command", metavar="<subcommand>")

    list_cmd = tasks_sub.add_parser("list", help="List available tasks.")
    list_cmd.add_argument(
        "--tasks-dir",
        type=Path,
        default=Path("tasks"),
        help="Directory containing task subdirectories (default: tasks).",
    )
    list_cmd.set_defaults(func=_cmd_tasks_list)

    validate_cmd = tasks_sub.add_parser("validate", help="Validate one task or all tasks.")
    validate_cmd.add_argument(
        "task_dir",
        nargs="?",
        type=Path,
        default=None,
        help="Path to a single task directory.",
    )
    validate_cmd.add_argument(
        "--all",
        action="store_true",
        help="Validate every task under --tasks-dir.",
    )
    validate_cmd.add_argument(
        "--tasks-dir",
        type=Path,
        default=Path("tasks"),
        help="Directory scanned by --all (default: tasks).",
    )
    validate_cmd.add_argument(
        "--runner",
        choices=("local", "docker"),
        default="docker",
        help="Runner backend for gate checks (default: docker).",
    )
    validate_cmd.set_defaults(func=_cmd_tasks_validate)

    def _tasks_help(_args: argparse.Namespace) -> int:
        tasks_parser.print_help()
        return EXIT_ERROR

    tasks_parser.set_defaults(func=_tasks_help)


def _cmd_run(args: argparse.Namespace) -> int:
    task_dir = Path(args.task_dir)
    try:
        task = load_task(task_dir)
    except Exception as exc:
        print(f"error: {_format_cli_error(exc)}", file=sys.stderr)
        return EXIT_ERROR

    try:
        options = _parse_key_value_options(args.options)
        backend = load_backend(str(args.backend), **options)
    except (BackendError, ValueError, TypeError) as exc:
        print(f"error: {_format_cli_error(exc)}", file=sys.stderr)
        return EXIT_ERROR
    except Exception as exc:
        print(f"error: {_format_cli_error(exc)}", file=sys.stderr)
        return EXIT_ERROR

    run_id = f"{datetime.now(UTC).strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
    trial_dir = Path(args.out) / run_id / task.id / backend.name / f"trial-{args.trial}"
    factory = _runner_factory(str(args.runner))

    try:
        record = run_trial(
            task,
            backend,
            factory,
            trial_dir,
            trial=int(args.trial),
            model=str(args.model),
        )
    except Exception as exc:
        print(f"error: {_format_cli_error(exc)}", file=sys.stderr)
        return EXIT_ERROR

    record_path = record.out_dir / "record.json"
    print(f"outcome: {record.outcome.value}")
    print(f"rounds: {record.rounds}")
    print(f"record: {record_path}")

    if record.outcome is Outcome.RESOLVED:
        return EXIT_OK
    if record.outcome is Outcome.INFRA_ERROR:
        return EXIT_ERROR
    return EXIT_FAILED


def _register_run_subcommand(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    run_cmd = subparsers.add_parser(
        "run",
        help="Run a single trial of a backend against a task.",
    )
    run_cmd.add_argument("task_dir", type=Path, help="Path to the task directory.")
    run_cmd.add_argument(
        "--backend",
        required=True,
        help="Backend module name under harness.backends.",
    )
    run_cmd.add_argument(
        "--model",
        default="",
        help="Model identifier recorded in RunRecord.",
    )
    run_cmd.add_argument(
        "--out",
        type=Path,
        default=Path("runs"),
        help="Base output directory for run artifacts (default: runs/).",
    )
    run_cmd.add_argument(
        "--runner",
        choices=("local", "docker"),
        default="docker",
        help="Runner backend for gate checks (default: docker).",
    )
    run_cmd.add_argument(
        "--option",
        action="append",
        dest="options",
        default=[],
        metavar="K=V",
        help="Backend option as key=value (may be repeated).",
    )
    run_cmd.add_argument(
        "--trial",
        type=int,
        default=0,
        help="Trial index recorded in RunRecord (default: 0).",
    )
    run_cmd.set_defaults(func=_cmd_run)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="harness",
        description="Run coding agents against tasks and judge the result with gates.",
    )
    parser.add_argument("--version", action="version", version=f"harness {__version__}")
    subparsers = parser.add_subparsers(dest="command", metavar="<command>")
    _register_gate_subcommand(subparsers)
    _register_image_parser(subparsers)
    _register_tasks_subcommand(subparsers)
    _register_run_subcommand(subparsers)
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
