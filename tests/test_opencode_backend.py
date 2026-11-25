"""Tests for ``harness.backends.opencode`` using the offline fake executable."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from harness.backends import load_backend
from harness.backends.opencode import (
    SESSION_EXPORT_FILENAME,
    TRAJECTORY_FILENAME,
    WARNINGS_FILENAME,
    OpencodeBackend,
    TemplateCollisionError,
    create,
    render_opencode_template,
)
from harness.contracts import Backend, Budget, Outcome, StopReason, Task
from harness.runners.local import LocalRunner
from harness.tasks import load_task
from harness.trial import run_trial
from harness.workspace import create_workspace

OPENCODE_FIXTURES = Path(__file__).parent / "fixtures" / "opencode"
FAKE_OPENCODE = OPENCODE_FIXTURES / "fake_opencode.py"
SAMPLE_TASK_DIR = Path(__file__).parent / "fixtures" / "tasks" / "01-sample"


def _write_scenario(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    scenario: dict[str, Any],
) -> Path:
    log_path = tmp_path / "invocations.jsonl"
    payload = dict(scenario)
    payload.setdefault("log_file", str(log_path))
    scenario_path = tmp_path / "scenario.json"
    scenario_path.write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setenv("FAKE_OPENCODE_SCENARIO", str(scenario_path))
    return log_path


def _read_invocations(log_path: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line)
        for line in log_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _pid_is_alive(pid: int) -> bool:
    if os.name == "nt":
        res = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
            capture_output=True,
            text=True,
            check=False,
        )
        return str(pid) in res.stdout
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def test_load_backend_creates_opencode_backend() -> None:
    backend = load_backend(
        "opencode",
        executable=[sys.executable, str(FAKE_OPENCODE)],
        model="openrouter/test-model",
        agent="builder",
    )
    assert isinstance(backend, OpencodeBackend)
    assert isinstance(backend, Backend)
    assert backend.name == "opencode"
    assert backend.model == "openrouter/test-model"
    assert backend.agent == "builder"


def test_create_uses_env_model_and_rejects_unknown_options(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("HARNESS_OPENCODE_MODEL", "provider/from-env")
    backend = create(executable="opencode")
    assert backend.model == "provider/from-env"

    with pytest.raises(ValueError, match="Unknown option"):
        create(bogus="1")


def test_render_template_jsonc_rules_and_mcp_disabled(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()

    written = render_opencode_template(
        ws,
        protected=("tests/**", "pyproject.toml"),
        max_steps=25,
    )
    assert (ws / "opencode.jsonc") in written
    assert (ws / ".opencode" / "agents" / "builder.md") in written
    assert (ws / ".opencode" / "plugins" / "protect.ts") in written

    cfg = json.loads((ws / "opencode.jsonc").read_text(encoding="utf-8"))
    perms = cfg["permissions"]
    assert isinstance(perms, list)

    allow_indices = [idx for idx, rule in enumerate(perms) if rule["effect"] == "allow"]
    deny_indices = [idx for idx, rule in enumerate(perms) if rule["effect"] == "deny"]
    assert allow_indices
    assert deny_indices
    assert max(allow_indices) < min(deny_indices)

    assert {"action": "edit", "resource": "*", "effect": "allow"} in perms
    assert {"action": "shell", "resource": "*", "effect": "allow"} in perms
    assert {"action": "external_directory", "resource": "*", "effect": "deny"} in perms
    assert {"action": "edit", "resource": ".harness/**", "effect": "deny"} in perms
    assert {"action": "read", "resource": ".harness/**", "effect": "deny"} in perms
    assert {"action": "edit", "resource": "opencode.jsonc", "effect": "deny"} in perms
    assert {"action": "edit", "resource": ".opencode/**", "effect": "deny"} in perms
    assert {"action": "edit", "resource": "tests/**", "effect": "deny"} in perms
    assert {"action": "edit", "resource": "pyproject.toml", "effect": "deny"} in perms

    assert cfg["mcp"]["servers"]["gates"]["disabled"] is True

    builder = (ws / ".opencode" / "agents" / "builder.md").read_text(encoding="utf-8")
    assert "mode: primary" in builder
    assert "steps: 25" in builder
    assert "`tests/**`" in builder
    assert "`pyproject.toml`" in builder

    plugin = (ws / ".opencode" / "plugins" / "protect.ts").read_text(encoding="utf-8")
    assert 'from "@opencode/plugin"' not in plugin
    assert '"tests/**"' in plugin
    assert '"pyproject.toml"' in plugin
    assert '".harness/**"' in plugin


def test_collision_with_agents_md_or_opencode_jsonc_fails_start(tmp_path: Path) -> None:
    task = load_task(SAMPLE_TASK_DIR)

    for colliding in ("AGENTS.md", "opencode.jsonc"):
        ws = tmp_path / f"ws-{colliding}"
        create_workspace(task, ws)
        (ws / colliding).write_text("existing\n", encoding="utf-8")

        backend = create(executable=[sys.executable, str(FAKE_OPENCODE)], model="prov/mod")
        turn = backend.start(task, ws, Budget(), tmp_path / f"out-{colliding}")

        assert turn.stop_reason is StopReason.ERROR
        assert colliding in turn.error
        assert turn.usage.known is False

    with pytest.raises(TemplateCollisionError, match=r"AGENTS\.md"):
        render_opencode_template(tmp_path / "ws-AGENTS.md")


def test_start_and_resume_argv_and_session_export(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task = load_task(SAMPLE_TASK_DIR)
    ws = tmp_path / "ws"
    out_dir = tmp_path / "out"
    create_workspace(task, ws)

    log_path = _write_scenario(
        tmp_path,
        monkeypatch,
        {
            "turns": [
                {
                    "events_file": str(OPENCODE_FIXTURES / "run.jsonl"),
                    "write_files": {"round1.txt": "r1\n"},
                },
                {
                    "events_file": str(OPENCODE_FIXTURES / "resume.jsonl"),
                    "write_files": {"round2.txt": "r2\n"},
                },
            ],
            "export": {"json_file": str(OPENCODE_FIXTURES / "session_export.json")},
        },
    )

    backend = create(
        executable=[sys.executable, str(FAKE_OPENCODE)],
        model="openrouter/test-model",
        agent="builder",
    )

    turn1 = backend.start(task, ws, Budget(max_steps=40, max_seconds=30.0), out_dir)
    assert turn1.stop_reason is StopReason.DONE
    assert turn1.session == "ses_debb4fc93ffe72PlKWq5MJPPrL"
    assert turn1.usage.steps == 3
    assert turn1.usage.known is True
    assert turn1.trajectory_path == out_dir / TRAJECTORY_FILENAME
    assert (out_dir / SESSION_EXPORT_FILENAME).is_file()
    assert (ws / "round1.txt").read_text(encoding="utf-8") == "r1\n"

    feedback = "Gate `tests` did not pass: 1 hidden test(s) failed"
    turn2 = backend.resume(
        turn1.session,
        feedback,
        ws,
        Budget(max_steps=12, max_seconds=30.0),
        out_dir,
    )
    assert turn2.stop_reason is StopReason.DONE
    assert turn2.session == turn1.session
    assert turn2.usage.steps == 3
    assert turn2.usage.known is True
    assert (ws / "round2.txt").read_text(encoding="utf-8") == "r2\n"
    assert "steps: 12" in (ws / ".opencode" / "agents" / "builder.md").read_text(encoding="utf-8")

    invocations = _read_invocations(log_path)
    run_calls = [call for call in invocations if call["argv"][0] == "run"]
    export_calls = [call for call in invocations if call["argv"][0] == "session"]

    assert run_calls[0]["argv"] == [
        "run",
        "--standalone",
        "--auto",
        "--format",
        "json",
        "--agent",
        "builder",
        "--model",
        "openrouter/test-model",
        task.instruction,
    ]
    assert Path(run_calls[0]["cwd"]).resolve() == ws.resolve()

    assert run_calls[1]["argv"] == [
        "run",
        "--standalone",
        "--auto",
        "--format",
        "json",
        "--agent",
        "builder",
        "--model",
        "openrouter/test-model",
        "--session",
        "ses_debb4fc93ffe72PlKWq5MJPPrL",
        feedback,
    ]
    assert Path(run_calls[1]["cwd"]).resolve() == ws.resolve()

    assert len(export_calls) == 2
    assert export_calls[0]["argv"] == [
        "session",
        "export",
        "--standalone",
        "ses_debb4fc93ffe72PlKWq5MJPPrL",
    ]


def test_run_trial_resolves_in_two_rounds_after_feedback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task = load_task(SAMPLE_TASK_DIR)
    log_path = _write_scenario(
        tmp_path,
        monkeypatch,
        {
            "turns": [
                {
                    "events_file": str(OPENCODE_FIXTURES / "run.jsonl"),
                    "overlay_dir": str(task.root / "wrong"),
                },
                {
                    "events_file": str(OPENCODE_FIXTURES / "resume.jsonl"),
                    "overlay_dir": str(task.oracle_dir),
                },
            ],
            "export": {"json_file": str(OPENCODE_FIXTURES / "session_export.json")},
        },
    )

    backend = create(
        executable=[sys.executable, str(FAKE_OPENCODE)],
        model="openrouter/test-model",
    )
    record = run_trial(
        task, backend, LocalRunner, tmp_path / "trial", model="openrouter/test-model"
    )

    assert record.outcome is Outcome.RESOLVED
    assert record.rounds == 2
    assert record.first_failed_gate == "tests"
    assert record.usage.steps == 6
    assert record.usage.known is True

    invocations = _read_invocations(log_path)
    run_calls = [call for call in invocations if call["argv"][0] == "run"]
    assert len(run_calls) == 2
    assert "--session" in run_calls[1]["argv"]
    assert "Gate `tests` did not pass" in run_calls[1]["argv"][-1]


def test_timeout_kills_process_tree_including_children(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task = load_task(SAMPLE_TASK_DIR)
    ws = tmp_path / "ws"
    out_dir = tmp_path / "out"
    create_workspace(task, ws)
    child_pid_file = tmp_path / "child.pid"

    _write_scenario(
        tmp_path,
        monkeypatch,
        {
            "turns": [{"hang_with_child_pid_file": str(child_pid_file)}],
        },
    )

    backend = create(executable=[sys.executable, str(FAKE_OPENCODE)], model="prov/mod")
    turn = backend.start(task, ws, Budget(max_steps=10, max_seconds=1.5), out_dir)

    assert turn.stop_reason is StopReason.TIME_LIMIT
    assert turn.session == "ses_hanging"
    assert child_pid_file.is_file()
    child_pid = int(child_pid_file.read_text(encoding="utf-8").strip())

    # Allow OS a brief moment to finish reaping the killed descendant.
    deadline = time.monotonic() + 3.0
    while _pid_is_alive(child_pid) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not _pid_is_alive(child_pid), f"child process {child_pid} survived timeout kill"


def test_nonzero_exit_returns_error_with_stderr(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task = load_task(SAMPLE_TASK_DIR)
    ws = tmp_path / "ws"
    out_dir = tmp_path / "out"
    create_workspace(task, ws)

    _write_scenario(
        tmp_path,
        monkeypatch,
        {
            "turns": [
                {
                    "events_file": str(OPENCODE_FIXTURES / "bad_model.jsonl"),
                    "stderr": "fatal: provider connection refused\ntrace line 2\n",
                    "exit_code": 1,
                }
            ],
        },
    )

    backend = create(executable=[sys.executable, str(FAKE_OPENCODE)], model="bad/model")
    turn = backend.start(task, ws, Budget(max_steps=10, max_seconds=10.0), out_dir)

    assert turn.stop_reason is StopReason.ERROR
    assert "provider connection refused" in turn.error
    assert "trace line 2" in turn.error


def test_step_limit_event_maps_to_step_limit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task = load_task(SAMPLE_TASK_DIR)
    ws = tmp_path / "ws"
    out_dir = tmp_path / "out"
    create_workspace(task, ws)

    _write_scenario(
        tmp_path,
        monkeypatch,
        {
            "turns": [{"events_file": str(OPENCODE_FIXTURES / "step_limit.jsonl")}],
            "export": {"json_file": str(OPENCODE_FIXTURES / "session_export.json")},
        },
    )

    backend = create(executable=[sys.executable, str(FAKE_OPENCODE)], model="prov/mod")
    turn = backend.start(task, ws, Budget(max_steps=1, max_seconds=10.0), out_dir)

    assert turn.stop_reason is StopReason.STEP_LIMIT
    assert turn.usage.steps == 1
    assert turn.usage.known is False


def test_export_failure_is_warning_not_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task = load_task(SAMPLE_TASK_DIR)
    ws = tmp_path / "ws"
    out_dir = tmp_path / "out"
    create_workspace(task, ws)

    _write_scenario(
        tmp_path,
        monkeypatch,
        {
            "turns": [{"events_file": str(OPENCODE_FIXTURES / "run.jsonl")}],
            "export": {"exit_code": 1, "stderr": "session database locked\n"},
        },
    )

    backend = create(executable=[sys.executable, str(FAKE_OPENCODE)], model="prov/mod")
    turn = backend.start(task, ws, Budget(max_steps=10, max_seconds=10.0), out_dir)

    assert turn.stop_reason is StopReason.DONE
    assert turn.error == ""
    assert not (out_dir / SESSION_EXPORT_FILENAME).exists()
    assert backend.warnings
    assert "session export exited with code 1" in backend.warnings[0]
    assert (out_dir / WARNINGS_FILENAME).is_file()


def test_backend_never_reads_task_root_or_hidden_dir(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "src").mkdir()
    (ws / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")

    # Point task.root to a non-existent path: start() must only use instruction & protected.
    fake_root = tmp_path / "nonexistent-task-root"
    task = Task(
        id="confined-task",
        root=fake_root,
        instruction="Implement the function cleanly.",
        protected=("tests/**",),
    )

    log_path = _write_scenario(
        tmp_path,
        monkeypatch,
        {
            "turns": [{"events_file": str(OPENCODE_FIXTURES / "run.jsonl")}],
            "export": {"json_file": str(OPENCODE_FIXTURES / "session_export.json")},
        },
    )

    backend = create(executable=[sys.executable, str(FAKE_OPENCODE)], model="prov/mod")
    turn = backend.start(task, ws, Budget(max_steps=10, max_seconds=10.0), tmp_path / "out")

    assert turn.stop_reason is StopReason.DONE
    log_text = log_path.read_text(encoding="utf-8")
    assert "nonexistent-task-root" not in log_text
    assert "hidden" not in log_text


def test_resume_rejects_empty_session(tmp_path: Path) -> None:
    backend = create(executable=[sys.executable, str(FAKE_OPENCODE)], model="prov/mod")
    turn = backend.resume("", "fix it", tmp_path, Budget(), tmp_path / "out")
    assert turn.stop_reason is StopReason.ERROR
    assert "session" in turn.error.lower()


def test_zero_budget_and_missing_executable_handling(tmp_path: Path) -> None:
    task = load_task(SAMPLE_TASK_DIR)
    ws = tmp_path / "ws"
    create_workspace(task, ws)

    backend = create(executable="nonexistent-opencode-binary-xyz-999", model="prov/mod")
    t_time = backend.start(task, ws, Budget(max_steps=5, max_seconds=0.0), tmp_path / "out1")
    assert t_time.stop_reason is StopReason.TIME_LIMIT

    t_steps = backend.resume(
        "ses_1", "fb", ws, Budget(max_steps=0, max_seconds=10.0), tmp_path / "out1"
    )
    assert t_steps.stop_reason is StopReason.STEP_LIMIT

    t_missing = backend.resume(
        "ses_1", "fb", ws, Budget(max_steps=5, max_seconds=10.0), tmp_path / "out1"
    )
    assert t_missing.stop_reason is StopReason.ERROR
    assert "failed to start opencode" in t_missing.error


def test_export_timeout_is_warning_not_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task = load_task(SAMPLE_TASK_DIR)
    ws = tmp_path / "ws"
    out_dir = tmp_path / "out"
    create_workspace(task, ws)

    _write_scenario(
        tmp_path,
        monkeypatch,
        {
            "turns": [{"events_file": str(OPENCODE_FIXTURES / "run.jsonl")}],
            "export": {"sleep_s": 5.0, "stdout": "{}"},
        },
    )

    backend = create(
        executable=[sys.executable, str(FAKE_OPENCODE)],
        model="prov/mod",
        export_timeout_s=0.3,
    )
    turn = backend.start(task, ws, Budget(max_steps=10, max_seconds=10.0), out_dir)
    assert turn.stop_reason is StopReason.DONE
    assert turn.error == ""
    assert any("timed out" in w for w in backend.warnings)
