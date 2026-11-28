"""Fake ``opencode`` CLI executable for deterministic offline tests.

Launched as ``sys.executable fake_opencode.py ...`` so it runs identically on
Windows and Linux without requiring opencode, bash, or Docker.

Behavior is driven by the JSON scenario file referenced by the
``FAKE_OPENCODE_SCENARIO`` environment variable.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any


def _load_scenario() -> tuple[Path, dict[str, Any]]:
    raw_path = os.environ.get("FAKE_OPENCODE_SCENARIO")
    if not raw_path:
        sys.stderr.write("FAKE_OPENCODE_SCENARIO is not set\n")
        raise SystemExit(2)
    path = Path(raw_path)
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        sys.stderr.write("FAKE_OPENCODE_SCENARIO must contain a JSON object\n")
        raise SystemExit(2)
    return path, data


def _append_log(scenario: dict[str, Any], argv: list[str]) -> None:
    log_file = scenario.get("log_file")
    if not isinstance(log_file, str) or not log_file:
        return
    entry = {"argv": argv, "cwd": str(Path.cwd())}
    path = Path(log_file)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")


def _next_counter_index(scenario_path: Path, suffix: str) -> int:
    counter_path = scenario_path.with_suffix(scenario_path.suffix + suffix)
    idx = 0
    if counter_path.is_file():
        try:
            idx = int(counter_path.read_text(encoding="utf-8").strip())
        except ValueError:
            idx = 0
    counter_path.write_text(str(idx + 1), encoding="utf-8")
    return idx


def _next_turn_index(scenario_path: Path) -> int:
    return _next_counter_index(scenario_path, ".count")


def _handle_run(argv: list[str], scenario_path: Path, scenario: dict[str, Any]) -> int:
    parser = argparse.ArgumentParser(prog="opencode run")
    parser.add_argument("--standalone", action="store_true")
    parser.add_argument("--auto", action="store_true")
    parser.add_argument("--format", default="default")
    parser.add_argument("--agent", default=None)
    parser.add_argument("--model", "-m", default=None)
    parser.add_argument("--session", "-s", default=None)
    parser.add_argument("--title", default=None)
    parser.add_argument("message", nargs="?")
    parser.parse_args(argv)

    turns = scenario.get("turns")
    if not isinstance(turns, list) or not turns:
        sys.stderr.write("scenario defines no turns\n")
        return 2

    turn_idx = _next_turn_index(scenario_path)
    spec = turns[min(turn_idx, len(turns) - 1)]
    if not isinstance(spec, dict):
        sys.stderr.write("turn spec must be an object\n")
        return 2

    hang_pid_file = spec.get("hang_with_child_pid_file")
    if isinstance(hang_pid_file, str) and hang_pid_file:
        pid_path = Path(hang_pid_file)
        pid_path.parent.mkdir(parents=True, exist_ok=True)
        child_code = (
            "import os, pathlib, time; "
            f"pathlib.Path({str(pid_path)!r}).write_text(str(os.getpid()), encoding='utf-8'); "
            "time.sleep(300)"
        )
        subprocess.Popen(
            [sys.executable, "-c", child_code],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        deadline = time.monotonic() + 5.0
        while not pid_path.is_file() and time.monotonic() < deadline:
            time.sleep(0.02)
        sys.stdout.write(
            json.dumps(
                {
                    "type": "step_start",
                    "timestamp": 1795636792657,
                    "sessionID": "ses_hanging",
                    "part": {"type": "step-start"},
                }
            )
            + "\n"
        )
        sys.stdout.flush()
        time.sleep(300)
        return 0

    copy_before_edit = spec.get("copy_before_edit")
    if isinstance(copy_before_edit, dict):
        for rel, dest in copy_before_edit.items():
            src = Path.cwd() / str(rel)
            dst = Path(str(dest))
            dst.parent.mkdir(parents=True, exist_ok=True)
            if src.is_file():
                dst.write_bytes(src.read_bytes())

    overlay_dir = spec.get("overlay_dir")
    if isinstance(overlay_dir, str) and overlay_dir:
        shutil.copytree(Path(overlay_dir), Path.cwd(), dirs_exist_ok=True)

    write_files = spec.get("write_files")
    if isinstance(write_files, dict):
        for rel, content in write_files.items():
            target = Path.cwd() / str(rel)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(str(content), encoding="utf-8")

    delete_files = spec.get("delete_files")
    if isinstance(delete_files, list):
        for rel in delete_files:
            target = Path.cwd() / str(rel)
            target.unlink(missing_ok=True)

    sleep_s = spec.get("sleep_s", 0.0)
    if isinstance(sleep_s, (int, float)) and sleep_s > 0:
        time.sleep(float(sleep_s))

    events_file = spec.get("events_file")
    if isinstance(events_file, str) and events_file:
        for line in Path(events_file).read_text(encoding="utf-8").splitlines():
            sys.stdout.write(line + "\n")
            sys.stdout.flush()

    raw_lines = spec.get("stdout_lines")
    if isinstance(raw_lines, list):
        for line in raw_lines:
            sys.stdout.write(str(line) + "\n")
            sys.stdout.flush()

    raw_tail = spec.get("stdout_tail")
    if isinstance(raw_tail, str) and raw_tail:
        # Written without a newline, like a process cut off mid-line.
        sys.stdout.write(raw_tail)
        sys.stdout.flush()

    stderr_text = spec.get("stderr")
    if isinstance(stderr_text, str) and stderr_text:
        sys.stderr.write(stderr_text)
        sys.stderr.flush()

    exit_code = spec.get("exit_code", 0)
    return int(exit_code)


def _handle_session(argv: list[str], scenario_path: Path, scenario: dict[str, Any]) -> int:
    if not argv or argv[0] != "export":
        sys.stderr.write(f"unsupported session subcommand: {argv!r}\n")
        return 2

    parser = argparse.ArgumentParser(prog="opencode session export")
    parser.add_argument("--standalone", action="store_true")
    parser.add_argument("--sanitize", action="store_true")
    parser.add_argument("session_id")
    parser.parse_args(argv[1:])

    exports = scenario.get("exports")
    if isinstance(exports, list) and exports:
        idx = _next_counter_index(scenario_path, ".export_count")
        export_spec = exports[min(idx, len(exports) - 1)]
    else:
        export_spec = scenario.get("export")
    if not isinstance(export_spec, dict):
        return 0

    sleep_s = export_spec.get("sleep_s", 0.0)
    if isinstance(sleep_s, (int, float)) and sleep_s > 0:
        time.sleep(float(sleep_s))

    stderr_text = export_spec.get("stderr")
    if isinstance(stderr_text, str) and stderr_text:
        sys.stderr.write(stderr_text)
        sys.stderr.flush()

    exit_code = int(export_spec.get("exit_code", 0))
    if exit_code != 0:
        return exit_code

    json_file = export_spec.get("json_file")
    if isinstance(json_file, str) and json_file:
        sys.stdout.write(Path(json_file).read_text(encoding="utf-8"))
        sys.stdout.flush()
    else:
        raw_text = export_spec.get("stdout", "{}")
        sys.stdout.write(str(raw_text))
        sys.stdout.flush()
    return 0


def main(argv: list[str]) -> int:
    scenario_path, scenario = _load_scenario()
    _append_log(scenario, argv)
    if not argv:
        sys.stderr.write("missing subcommand\n")
        return 2
    subcommand = argv[0]
    if subcommand == "run":
        return _handle_run(argv[1:], scenario_path, scenario)
    if subcommand == "session":
        return _handle_session(argv[1:], scenario_path, scenario)
    sys.stderr.write(f"unknown subcommand: {subcommand}\n")
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
