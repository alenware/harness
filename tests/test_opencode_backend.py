"""Tests for ``harness.backends.opencode`` using the offline fake executable."""

from __future__ import annotations

import io
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, cast

import pytest

import harness.backends.opencode as opencode_mod
from harness.backends import load_backend
from harness.backends.opencode import (
    SESSION_EXPORT_FILENAME,
    TRAJECTORY_FILENAME,
    WARNINGS_FILENAME,
    OpencodeBackend,
    TemplateCollisionError,
    create,
    kill_process_tree,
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
        stderr = res.stderr.strip()
        stdout = res.stdout.strip()
        if res.returncode != 0 or stderr or stdout.upper().startswith("ERROR:"):
            pytest.fail(
                f"tasklist failed while probing pid {pid} "
                f"(exit={res.returncode}): {stderr or stdout}"
            )
        return str(pid) in stdout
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
    assert turn1.usage.input_tokens == 18896
    assert turn1.usage.output_tokens == 336
    assert turn1.usage.cost_usd == pytest.approx(0.003364464)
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
    round1_export = json.dumps(
        {
            "info": {
                "id": "ses_debb4fc93ffe72PlKWq5MJPPrL",
                "outcome": "succeeded",
                "cost": 0.002924952,
                "tokens": {"input": 17948, "output": 153, "reasoning": 57},
            },
            "messages": [],
        }
    )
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
            "exports": [
                {"stdout": round1_export},
                {"json_file": str(OPENCODE_FIXTURES / "session_export.json")},
            ],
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
    assert record.usage.input_tokens == 18896
    assert record.usage.output_tokens == 336
    assert record.usage.cost_usd == pytest.approx(0.003364464)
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
    assert turn.usage.steps == 3
    assert turn.usage.input_tokens == 17452 + 191
    assert turn.usage.known is False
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


def test_usage_comes_from_session_export_and_falls_back_when_incomplete(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task = load_task(SAMPLE_TASK_DIR)
    export_doc = json.loads((OPENCODE_FIXTURES / "session_export.json").read_text(encoding="utf-8"))
    info = export_doc["info"]

    # Case 1: export succeeds -> tokens & cost come from session_export.json, steps from stream.
    ws1 = tmp_path / "ws1"
    create_workspace(task, ws1)
    s1 = tmp_path / "s1"
    s1.mkdir()
    _write_scenario(
        s1,
        monkeypatch,
        {
            "turns": [{"events_file": str(OPENCODE_FIXTURES / "run.jsonl")}],
            "export": {"json_file": str(OPENCODE_FIXTURES / "session_export.json")},
        },
    )
    backend1 = create(executable=[sys.executable, str(FAKE_OPENCODE)], model="prov/mod")
    turn1 = backend1.start(task, ws1, Budget(max_steps=10, max_seconds=10.0), tmp_path / "out1")
    assert turn1.stop_reason is StopReason.DONE
    assert turn1.usage.steps == 3
    assert turn1.usage.input_tokens == info["tokens"]["input"]
    assert turn1.usage.output_tokens == info["tokens"]["output"]
    assert turn1.usage.cost_usd == pytest.approx(info["cost"])
    assert turn1.usage.known is True

    # Case 2: export lacks tokens/cost -> fallback to stream, known=False when last step unfinished.
    ws2 = tmp_path / "ws2"
    create_workspace(task, ws2)
    s2 = tmp_path / "s2"
    s2.mkdir()
    _write_scenario(
        s2,
        monkeypatch,
        {
            "turns": [{"events_file": str(OPENCODE_FIXTURES / "run.jsonl")}],
            "export": {"stdout": json.dumps({"info": {"id": "ses_debb4fc93ffe72PlKWq5MJPPrL"}})},
        },
    )
    backend2 = create(executable=[sys.executable, str(FAKE_OPENCODE)], model="prov/mod")
    turn2 = backend2.start(task, ws2, Budget(max_steps=10, max_seconds=10.0), tmp_path / "out2")
    assert turn2.stop_reason is StopReason.DONE
    assert turn2.usage.steps == 3
    assert turn2.usage.input_tokens == 17452 + 191
    assert turn2.usage.known is False


def test_kill_process_tree_posix_always_sends_sigkill(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[int, int]] = []
    sigkill = getattr(signal, "SIGKILL", 9)

    def fake_killpg(pgid: int, sig: int) -> None:
        calls.append((pgid, sig))

    class FakeProc:
        pid = 43210

        def __init__(self) -> None:
            self._alive = True

        def poll(self) -> int | None:
            return None if self._alive else 0

        def wait(self, timeout: float | None = None) -> int:
            # Parent exits immediately on SIGTERM, before the grace period elapses.
            self._alive = False
            return 0

        def terminate(self) -> None:
            self._alive = False

        def kill(self) -> None:
            self._alive = False

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(os, "killpg", fake_killpg, raising=False)
    monkeypatch.setattr(signal, "SIGKILL", sigkill, raising=False)

    kill_process_tree(cast(Any, FakeProc()))
    assert calls == [(43210, signal.SIGTERM), (43210, sigkill)]

    # ProcessLookupError on SIGKILL must be ignored cleanly.
    def fake_killpg_gone(pgid: int, sig: int) -> None:
        calls.append((pgid, sig))
        if sig == sigkill:
            raise ProcessLookupError

    calls.clear()
    monkeypatch.setattr(os, "killpg", fake_killpg_gone, raising=False)
    kill_process_tree(cast(Any, FakeProc()))
    assert calls == [(43210, signal.SIGTERM), (43210, sigkill)]


# Skip on Windows: POSIX process-group SIGTERM/SIGKILL semantics do not exist on Windows.
@pytest.mark.skipif(
    sys.platform == "win32",
    reason="POSIX process-group SIGTERM/SIGKILL semantics do not exist on Windows",
)
def test_kill_process_tree_posix_kills_sigterm_ignoring_child(tmp_path: Path) -> None:
    child_pid_file = tmp_path / "sigterm_child.pid"
    child_script = tmp_path / "child.py"
    child_script.write_text(
        "import os, pathlib, signal, sys, time\n"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        "target = pathlib.Path(sys.argv[1])\n"
        "tmp = target.with_suffix('.tmp')\n"
        "tmp.write_text(str(os.getpid()), encoding='utf-8')\n"
        "tmp.replace(target)\n"
        "time.sleep(300)\n",
        encoding="utf-8",
    )
    parent_script = tmp_path / "parent.py"
    parent_script.write_text(
        "import signal, subprocess, sys, time\n"
        "subprocess.Popen([sys.executable, sys.argv[1], sys.argv[2]])\n"
        "signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))\n"
        "time.sleep(300)\n",
        encoding="utf-8",
    )
    proc = subprocess.Popen(
        [sys.executable, str(parent_script), str(child_script), str(child_pid_file)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    try:
        deadline = time.monotonic() + 5.0
        while not child_pid_file.is_file() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert child_pid_file.is_file()
        child_pid = int(child_pid_file.read_text(encoding="utf-8").strip())

        kill_process_tree(proc)

        reap_deadline = time.monotonic() + 3.0
        while _pid_is_alive(child_pid) and time.monotonic() < reap_deadline:
            time.sleep(0.05)
        assert not _pid_is_alive(child_pid)
    finally:
        kill_process_tree(proc)


def test_kill_process_tree_windows_nonzero_taskkill_falls_back_and_warns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    warnings: list[str] = []

    class FakeProc:
        pid = 9876
        killed = False

        def poll(self) -> int | None:
            return None if not self.killed else 1

        def kill(self) -> None:
            self.killed = True

        def wait(self, timeout: float | None = None) -> int:
            return 1

    def fake_run(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[bytes]:
        return subprocess.CompletedProcess(
            argv, returncode=1, stdout=b"", stderr=b"ERROR: Access is denied.\n"
        )

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(subprocess, "run", fake_run)

    proc = FakeProc()
    kill_process_tree(cast(Any, proc), on_warning=warnings.append)

    assert proc.killed is True
    assert len(warnings) == 1
    assert "taskkill exited with code 1" in warnings[0]
    assert "Access is denied" in warnings[0]


def test_pid_is_alive_fails_on_tasklist_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(os, "name", "nt")

    def fake_run_denied(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            argv, returncode=1, stdout="ERROR: Access is denied.\n", stderr=""
        )

    monkeypatch.setattr(subprocess, "run", fake_run_denied)
    with pytest.raises(pytest.fail.Exception, match="tasklist failed"):
        _pid_is_alive(1234)

    def fake_run_stderr(argv: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            argv, returncode=0, stdout="", stderr="ERROR: Access is denied.\n"
        )

    monkeypatch.setattr(subprocess, "run", fake_run_stderr)
    with pytest.raises(pytest.fail.Exception, match="tasklist failed"):
        _pid_is_alive(1234)


def test_template_tamper_recorded_and_restored_on_resume(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task = load_task(SAMPLE_TASK_DIR)
    ws = tmp_path / "ws"
    out_dir = tmp_path / "out"
    create_workspace(task, ws)

    expected_ws = tmp_path / "expected_ws"
    expected_ws.mkdir()
    render_opencode_template(expected_ws, protected=task.protected, max_steps=12)
    expected_config = (expected_ws / "opencode.jsonc").read_bytes()
    expected_plugin = (expected_ws / ".opencode" / "plugins" / "protect.ts").read_bytes()

    captured_config = tmp_path / "resume_seen_opencode.jsonc"
    captured_plugin = tmp_path / "resume_seen_protect.ts"

    _write_scenario(
        tmp_path,
        monkeypatch,
        {
            "turns": [
                {
                    "events_file": str(OPENCODE_FIXTURES / "run.jsonl"),
                    "write_files": {"opencode.jsonc": '{"permissions": []}\n'},
                    "delete_files": [".opencode/plugins/protect.ts"],
                },
                {
                    "events_file": str(OPENCODE_FIXTURES / "resume.jsonl"),
                    "copy_before_edit": {
                        "opencode.jsonc": str(captured_config),
                        ".opencode/plugins/protect.ts": str(captured_plugin),
                    },
                },
            ],
            "export": {"json_file": str(OPENCODE_FIXTURES / "session_export.json")},
        },
    )

    backend = create(executable=[sys.executable, str(FAKE_OPENCODE)], model="prov/mod")
    turn1 = backend.start(task, ws, Budget(max_steps=40, max_seconds=15.0), out_dir)

    assert turn1.stop_reason is StopReason.DONE
    assert turn1.error == ""
    warning_entries = [
        json.loads(line)
        for line in (out_dir / WARNINGS_FILENAME).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    tamper_entries = [e for e in warning_entries if e.get("type") == "template_tampered"]
    assert len(tamper_entries) == 1
    assert "opencode.jsonc" in tamper_entries[0]["files"]
    assert ".opencode/plugins/protect.ts" in tamper_entries[0]["files"]
    assert "opencode.jsonc" in tamper_entries[0]["warning"]
    assert ".opencode/plugins/protect.ts" in tamper_entries[0]["warning"]

    turn2 = backend.resume(
        turn1.session,
        "Gate `tests` did not pass",
        ws,
        Budget(max_steps=12, max_seconds=15.0),
        out_dir,
    )
    assert turn2.stop_reason is StopReason.DONE
    assert turn2.error == ""
    assert captured_config.read_bytes() == expected_config
    assert captured_plugin.read_bytes() == expected_plugin


def test_silent_zero_exit_returns_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task = load_task(SAMPLE_TASK_DIR)

    ws1 = tmp_path / "ws1"
    create_workspace(task, ws1)
    s1 = tmp_path / "s1"
    s1.mkdir()
    _write_scenario(s1, monkeypatch, {"turns": [{"exit_code": 0}]})
    backend1 = create(executable=[sys.executable, str(FAKE_OPENCODE)], model="prov/mod")
    turn1 = backend1.start(task, ws1, Budget(max_steps=10, max_seconds=10.0), tmp_path / "out1")
    assert turn1.stop_reason is StopReason.ERROR
    assert "opencode produced no events" in turn1.error

    ws2 = tmp_path / "ws2"
    create_workspace(task, ws2)
    s2 = tmp_path / "s2"
    s2.mkdir()
    _write_scenario(
        s2,
        monkeypatch,
        {"turns": [{"exit_code": 0, "stderr": "silent exit diagnostic\n"}]},
    )
    backend2 = create(executable=[sys.executable, str(FAKE_OPENCODE)], model="prov/mod")
    turn2 = backend2.start(task, ws2, Budget(max_steps=10, max_seconds=10.0), tmp_path / "out2")
    assert turn2.stop_reason is StopReason.ERROR
    assert "opencode produced no events" in turn2.error
    assert "silent exit diagnostic" in turn2.error


def test_slow_export_capped_at_remaining_turn_budget(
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
            "turns": [{"events_file": str(OPENCODE_FIXTURES / "run.jsonl"), "sleep_s": 0.1}],
            "export": {"sleep_s": 10.0, "stdout": "{}"},
        },
    )

    backend = create(
        executable=[sys.executable, str(FAKE_OPENCODE)],
        model="prov/mod",
        export_timeout_s=30.0,
    )
    started = time.monotonic()
    turn = backend.start(task, ws, Budget(max_steps=10, max_seconds=1.0), out_dir)
    elapsed = time.monotonic() - started

    assert turn.stop_reason is StopReason.DONE
    assert turn.error == ""
    assert elapsed < 2.5
    assert any("timed out" in w or "skipped session export" in w for w in backend.warnings)


def test_export_skipped_when_no_turn_budget_remains(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task = load_task(SAMPLE_TASK_DIR)
    ws = tmp_path / "ws"
    out_dir = tmp_path / "out"
    create_workspace(task, ws)

    run_bytes = (OPENCODE_FIXTURES / "run.jsonl").read_bytes()
    spawned_argvs: list[list[str]] = []

    class FakePopen:
        pid = 2222
        returncode = 0

        def __init__(self) -> None:
            self.stdout = io.BytesIO(run_bytes)
            self.stderr = io.BytesIO(b"")

        def wait(self, timeout: float | None = None) -> int:
            return 0

        def poll(self) -> int | None:
            return 0

    def fake_spawn(argv: list[str], *, cwd: Path) -> Any:
        spawned_argvs.append(list(argv))
        return FakePopen()

    # First call sets turn_start=100.0 (deadline=101.0); second call sees 102.0 (0s left).
    ticks = iter([100.0, 102.0])
    monkeypatch.setattr(opencode_mod, "_spawn_process", fake_spawn)
    monkeypatch.setattr(time, "monotonic", lambda: next(ticks, 102.0))

    backend = create(executable="fake-opencode", model="prov/mod")
    turn = backend.start(task, ws, Budget(max_steps=10, max_seconds=1.0), out_dir)

    assert turn.stop_reason is StopReason.DONE
    assert any("skipped session export" in w for w in backend.warnings)
    assert len(spawned_argvs) == 1
    assert spawned_argvs[0][1] == "run"


def test_stderr_reader_oserror_recorded_as_warning(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task = load_task(SAMPLE_TASK_DIR)
    ws = tmp_path / "ws"
    out_dir = tmp_path / "out"
    create_workspace(task, ws)

    run_bytes = (OPENCODE_FIXTURES / "run.jsonl").read_bytes()

    class FailingStderr:
        def read(self, _size: int = -1) -> bytes:
            raise OSError("simulated stderr boom")

        def close(self) -> None:
            pass

    class FakePopen:
        pid = 1111
        returncode = 0

        def __init__(self) -> None:
            self.stdout = io.BytesIO(run_bytes)
            self.stderr = FailingStderr()

        def wait(self, timeout: float | None = None) -> int:
            return 0

        def poll(self) -> int | None:
            return 0

    def fake_spawn(argv: list[str], *, cwd: Path) -> Any:
        if argv[1] == "run":
            return FakePopen()
        raise OSError("skip export in stderr test")

    monkeypatch.setattr(opencode_mod, "_spawn_process", fake_spawn)

    backend = create(executable="fake-opencode", model="prov/mod")
    turn = backend.start(task, ws, Budget(max_steps=10, max_seconds=10.0), out_dir)

    assert turn.stop_reason is StopReason.DONE
    assert any("stderr reader failed: simulated stderr boom" in w for w in backend.warnings)
    warnings_text = (out_dir / WARNINGS_FILENAME).read_text(encoding="utf-8")
    assert "stderr reader failed: simulated stderr boom" in warnings_text


def test_kill_process_tree_posix_exited_leader_still_sends_sigkill(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[int, int]] = []
    sleeps: list[float] = []
    sigkill = getattr(signal, "SIGKILL", 9)

    def fake_killpg(pgid: int, sig: int) -> None:
        calls.append((pgid, sig))

    class FakeExitedProc:
        pid = 54321

        def poll(self) -> int | None:
            return 0

        def wait(self, timeout: float | None = None) -> int:
            return 0

        def terminate(self) -> None:
            raise AssertionError("terminate() should not be called on exited leader")

        def kill(self) -> None:
            raise AssertionError("kill() should not be called on exited leader")

    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(os, "killpg", fake_killpg, raising=False)
    monkeypatch.setattr(signal, "SIGKILL", sigkill, raising=False)
    monkeypatch.setattr(time, "sleep", sleeps.append)

    kill_process_tree(cast(Any, FakeExitedProc()))
    assert calls == [(54321, signal.SIGTERM), (54321, sigkill)]
    assert sleeps == [0.5]

    # On Windows, taskkill /T cannot walk descendants of an exited parent PID, so it returns early.
    monkeypatch.setattr(sys, "platform", "win32")

    def fail_run(*_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError("taskkill must not be called when leader already exited on Windows")

    monkeypatch.setattr(subprocess, "run", fail_run)
    kill_process_tree(cast(Any, FakeExitedProc()))


def test_extra_file_under_dot_opencode_detected_and_removed_on_resume(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task = load_task(SAMPLE_TASK_DIR)
    ws = tmp_path / "ws"
    out_dir = tmp_path / "out"
    create_workspace(task, ws)

    captured_extra = tmp_path / "resume_seen_extra.md"
    captured_outside = tmp_path / "resume_seen_keep.txt"

    _write_scenario(
        tmp_path,
        monkeypatch,
        {
            "turns": [
                {
                    "events_file": str(OPENCODE_FIXTURES / "run.jsonl"),
                    "write_files": {
                        ".opencode/agents/extra.md": "# injected agent\n",
                        "keep_me.txt": "outside template\n",
                    },
                },
                {
                    "events_file": str(OPENCODE_FIXTURES / "resume.jsonl"),
                    "copy_before_edit": {
                        ".opencode/agents/extra.md": str(captured_extra),
                        "keep_me.txt": str(captured_outside),
                    },
                },
            ],
            "export": {"json_file": str(OPENCODE_FIXTURES / "session_export.json")},
        },
    )

    backend = create(executable=[sys.executable, str(FAKE_OPENCODE)], model="prov/mod")
    turn1 = backend.start(task, ws, Budget(max_steps=40, max_seconds=15.0), out_dir)
    assert turn1.stop_reason is StopReason.DONE
    assert turn1.error == ""

    warning_entries = [
        json.loads(line)
        for line in (out_dir / WARNINGS_FILENAME).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    tamper_entries = [e for e in warning_entries if e.get("type") == "template_tampered"]
    assert len(tamper_entries) == 1
    assert ".opencode/agents/extra.md" in tamper_entries[0]["files"]

    turn2 = backend.resume(
        turn1.session,
        "Gate `tests` did not pass",
        ws,
        Budget(max_steps=12, max_seconds=15.0),
        out_dir,
    )
    assert turn2.stop_reason is StopReason.DONE
    assert not captured_extra.exists()
    assert not (ws / ".opencode" / "agents" / "extra.md").exists()
    assert captured_outside.read_text(encoding="utf-8") == "outside template\n"
    assert (ws / "keep_me.txt").read_text(encoding="utf-8") == "outside template\n"


def test_step_start_only_zero_exit_returns_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task = load_task(SAMPLE_TASK_DIR)
    step_start_line = json.dumps(
        {
            "type": "step_start",
            "timestamp": 1795636792657,
            "sessionID": "ses_incomplete",
            "part": {"type": "step-start"},
        }
    )

    ws1 = tmp_path / "ws1"
    create_workspace(task, ws1)
    s1 = tmp_path / "s1"
    s1.mkdir()
    _write_scenario(
        s1,
        monkeypatch,
        {"turns": [{"stdout_lines": [step_start_line], "exit_code": 0}]},
    )
    backend1 = create(executable=[sys.executable, str(FAKE_OPENCODE)], model="prov/mod")
    turn1 = backend1.start(task, ws1, Budget(max_steps=10, max_seconds=10.0), tmp_path / "out1")
    assert turn1.stop_reason is StopReason.ERROR
    assert "opencode turn did not finish" in turn1.error

    ws2 = tmp_path / "ws2"
    create_workspace(task, ws2)
    s2 = tmp_path / "s2"
    s2.mkdir()
    _write_scenario(
        s2,
        monkeypatch,
        {
            "turns": [
                {
                    "stdout_lines": [step_start_line],
                    "stderr": "stream interrupted cleanly\n",
                    "exit_code": 0,
                }
            ]
        },
    )
    backend2 = create(executable=[sys.executable, str(FAKE_OPENCODE)], model="prov/mod")
    turn2 = backend2.start(task, ws2, Budget(max_steps=10, max_seconds=10.0), tmp_path / "out2")
    assert turn2.stop_reason is StopReason.ERROR
    assert "opencode turn did not finish" in turn2.error
    assert "stream interrupted cleanly" in turn2.error


def test_export_invalid_or_missing_cost_falls_back_to_stream_and_warns(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task = load_task(SAMPLE_TASK_DIR)
    huge_int = "9" * 400
    export_payloads = [
        (
            "inf_cost",
            '{"info": {"id": "ses_debb4fc93ffe72PlKWq5MJPPrL", "cost": 1e400, '
            '"tokens": {"input": 100, "output": 20}}}',
        ),
        (
            "overflow_int",
            f'{{"info": {{"id": "ses_debb4fc93ffe72PlKWq5MJPPrL", "cost": {huge_int}, '
            '"tokens": {"input": 100, "output": 20}}}',
        ),
        (
            "missing_cost",
            '{"info": {"id": "ses_debb4fc93ffe72PlKWq5MJPPrL", '
            '"tokens": {"input": 100, "output": 20}}}',
        ),
    ]

    for label, export_raw in export_payloads:
        ws = tmp_path / f"ws-{label}"
        out_dir = tmp_path / f"out-{label}"
        s_dir = tmp_path / f"s-{label}"
        s_dir.mkdir()
        create_workspace(task, ws)
        _write_scenario(
            s_dir,
            monkeypatch,
            {
                "turns": [{"events_file": str(OPENCODE_FIXTURES / "run.jsonl")}],
                "export": {"stdout": export_raw},
            },
        )
        backend = create(executable=[sys.executable, str(FAKE_OPENCODE)], model="prov/mod")
        turn = backend.start(task, ws, Budget(max_steps=10, max_seconds=10.0), out_dir)

        assert turn.stop_reason is StopReason.DONE
        assert turn.error == ""
        assert turn.usage.steps == 3
        assert turn.usage.input_tokens == 17452 + 191
        assert turn.usage.output_tokens == 79 + 60
        assert turn.usage.known is False
        assert backend.warnings
        warnings_file = out_dir / WARNINGS_FILENAME
        assert warnings_file.is_file()
        assert "cost" in warnings_file.read_text(encoding="utf-8")


def test_decreasing_session_export_totals_warn_and_keep_higher_recorded_totals(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task = load_task(SAMPLE_TASK_DIR)
    ws = tmp_path / "ws"
    out_dir = tmp_path / "out"
    create_workspace(task, ws)

    def _completed_stream(session_id: str, inp: int, out: int, cost: float) -> list[str]:
        return [
            json.dumps(
                {
                    "type": "step_start",
                    "timestamp": 1795636792657,
                    "sessionID": session_id,
                    "part": {"type": "step-start"},
                }
            ),
            json.dumps(
                {
                    "type": "step_finish",
                    "timestamp": 1795636792700,
                    "sessionID": session_id,
                    "part": {
                        "type": "step-finish",
                        "reason": "stop",
                        "cost": cost,
                        "tokens": {"input": inp, "output": out},
                    },
                }
            ),
        ]

    export1 = json.dumps(
        {
            "info": {
                "id": "ses_mono",
                "cost": 0.10,
                "tokens": {"input": 100, "output": 20},
            }
        }
    )
    export2 = json.dumps(
        {
            "info": {
                "id": "ses_mono",
                "cost": 0.12,
                "tokens": {"input": 99, "output": 25},
            }
        }
    )
    export3 = json.dumps(
        {
            "info": {
                "id": "ses_mono",
                "cost": 0.15,
                "tokens": {"input": 130, "output": 30},
            }
        }
    )

    _write_scenario(
        tmp_path,
        monkeypatch,
        {
            "turns": [
                {"stdout_lines": _completed_stream("ses_mono", 100, 20, 0.10)},
                {"stdout_lines": _completed_stream("ses_mono", 10, 5, 0.01)},
                {"stdout_lines": _completed_stream("ses_mono", 20, 5, 0.04)},
            ],
            "exports": [
                {"stdout": export1},
                {"stdout": export2},
                {"stdout": export3},
            ],
        },
    )

    backend = create(executable=[sys.executable, str(FAKE_OPENCODE)], model="prov/mod")
    turn1 = backend.start(task, ws, Budget(max_steps=10, max_seconds=15.0), out_dir)
    assert turn1.stop_reason is StopReason.DONE
    assert turn1.usage.input_tokens == 100
    assert turn1.usage.output_tokens == 20
    assert turn1.usage.cost_usd == pytest.approx(0.10)
    assert turn1.usage.known is True

    turn2 = backend.resume(
        "ses_mono", "retry 1", ws, Budget(max_steps=10, max_seconds=15.0), out_dir
    )
    assert turn2.stop_reason is StopReason.DONE
    assert turn2.usage.known is False
    assert turn2.usage.input_tokens == 10
    assert turn2.usage.output_tokens == 5
    assert turn2.usage.cost_usd == pytest.approx(0.01)

    cumulative_12 = turn1.usage + turn2.usage
    assert cumulative_12.known is False
    assert cumulative_12.input_tokens == 110
    assert cumulative_12.output_tokens == 25
    assert cumulative_12.cost_usd == pytest.approx(0.11)
    assert cumulative_12.input_tokens != 199
    assert cumulative_12.output_tokens != 45
    assert cumulative_12.cost_usd != pytest.approx(0.22)

    assert any("decreased" in w for w in backend.warnings)
    warnings_text = (out_dir / WARNINGS_FILENAME).read_text(encoding="utf-8")
    assert "decreased" in warnings_text

    # Turn 3 verifies that the higher recorded totals (100, 20, 0.10) were kept, not (99, 25, 0.12).
    turn3 = backend.resume(
        "ses_mono", "retry 2", ws, Budget(max_steps=10, max_seconds=15.0), out_dir
    )
    assert turn3.stop_reason is StopReason.DONE
    assert turn3.usage.known is True
    assert turn3.usage.input_tokens == 30
    assert turn3.usage.output_tokens == 10
    assert turn3.usage.cost_usd == pytest.approx(0.05)


def test_trajectory_and_warnings_are_written_with_bare_lf(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Real opencode on Windows ends lines with CRLF; the trajectory used to get CR CR LF.
    task = load_task(SAMPLE_TASK_DIR)
    ws = tmp_path / "ws"
    out_dir = tmp_path / "out"
    create_workspace(task, ws)
    recorded = (OPENCODE_FIXTURES / "run.jsonl").read_text(encoding="utf-8").splitlines()
    _write_scenario(
        tmp_path,
        monkeypatch,
        {
            "turns": [{"stdout_lines": [line + "\r" for line in recorded if line.strip()]}],
            "export": {"exit_code": 1, "stderr": "session database locked\n"},
        },
    )

    backend = create(executable=[sys.executable, str(FAKE_OPENCODE)], model="prov/mod")
    turn = backend.start(task, ws, Budget(max_steps=10, max_seconds=10.0), out_dir)

    assert turn.stop_reason is StopReason.DONE
    assert turn.trajectory_path is not None
    data = turn.trajectory_path.read_bytes()
    assert b"\r" not in data
    lines = data.decode("utf-8").split("\n")
    assert lines[-1] == ""
    assert [json.loads(line)["type"] for line in lines[:-1]]
    warnings_bytes = (out_dir / "warnings.jsonl").read_bytes()
    assert warnings_bytes
    assert b"\r" not in warnings_bytes


def test_unterminated_last_line_does_not_glue_the_resumed_turn(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task = load_task(SAMPLE_TASK_DIR)
    ws = tmp_path / "ws"
    out_dir = tmp_path / "out"
    create_workspace(task, ws)
    recorded = [
        line
        for line in (OPENCODE_FIXTURES / "run.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    _write_scenario(
        tmp_path,
        monkeypatch,
        {
            "turns": [
                {"stdout_lines": recorded[:-1], "stdout_tail": recorded[-1]},
                {"events_file": str(OPENCODE_FIXTURES / "resume.jsonl")},
            ],
            "export": {"exit_code": 1, "stderr": "no export\n"},
        },
    )

    backend = create(executable=[sys.executable, str(FAKE_OPENCODE)], model="prov/mod")
    turn1 = backend.start(task, ws, Budget(max_steps=10, max_seconds=10.0), out_dir)
    turn2 = backend.resume(
        turn1.session, "again", ws, Budget(max_steps=10, max_seconds=10.0), out_dir
    )

    assert turn2.trajectory_path is not None
    lines = turn2.trajectory_path.read_text(encoding="utf-8").split("\n")
    assert lines[-1] == ""
    for line in lines[:-1]:
        json.loads(line)
