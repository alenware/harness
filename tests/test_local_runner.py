from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from harness.contracts import Runner
from harness.runners.local import MAX_OUTPUT_CHARS, LocalRunner, cap_output


def _is_pid_alive(pid: int) -> bool:
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        process_query_limited_info = 0x1000
        still_active = 259
        error_access_denied = 5

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel32.GetExitCodeProcess.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL

        handle = kernel32.OpenProcess(process_query_limited_info, False, pid)
        if not handle:
            return ctypes.get_last_error() == error_access_denied
        try:
            exit_code = wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                raise OSError(ctypes.get_last_error(), f"GetExitCodeProcess failed for PID {pid}")
            return int(exit_code.value) == still_active
        finally:
            kernel32.CloseHandle(handle)
    else:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        return True


def test_pid_liveness_helper_distinguishes_live_and_dead_processes() -> None:
    assert _is_pid_alive(os.getpid()) is True
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(10)"])
    try:
        assert _is_pid_alive(proc.pid) is True
    finally:
        proc.terminate()
        proc.wait(timeout=5)
    assert _is_pid_alive(proc.pid) is False


def test_local_runner_satisfies_protocol(tmp_path: Path) -> None:
    runner = LocalRunner(tmp_path)
    assert isinstance(runner, Runner)
    assert runner.workspace == tmp_path.resolve()


def test_local_runner_basic_command_and_cwd(tmp_path: Path) -> None:
    sub = tmp_path / "subdir"
    sub.mkdir()
    runner = LocalRunner(tmp_path)
    res = runner.run(
        [sys.executable, "-c", "import os, sys; print(os.getcwd()); print('err', file=sys.stderr)"],
        cwd="subdir",
    )
    assert res.exit_code == 0
    assert not res.timed_out
    assert Path(res.stdout.strip()).resolve() == sub.resolve()
    assert res.stderr.strip() == "err"
    assert res.duration_s >= 0.0


def test_local_runner_rejects_escaping_cwd(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    runner = LocalRunner(ws)
    with pytest.raises(ValueError, match="escapes workspace"):
        runner.run([sys.executable, "-c", "pass"], cwd="..")
    with pytest.raises(ValueError, match="escapes workspace"):
        runner.run([sys.executable, "-c", "pass"], cwd=str(tmp_path))


def test_local_runner_rejects_empty_argv(tmp_path: Path) -> None:
    runner = LocalRunner(tmp_path)
    with pytest.raises(ValueError, match="argv"):
        runner.run([])


def test_local_runner_strips_parent_env_and_merges_extra(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HARNESS_SECRET_API_KEY", "super-secret-value")
    runner = LocalRunner(tmp_path)
    res = runner.run(
        [
            sys.executable,
            "-c",
            (
                "import os; "
                "print('SECRET=' + str(os.environ.get('HARNESS_SECRET_API_KEY'))); "
                "print('EXTRA=' + str(os.environ.get('MY_EXTRA'))); "
                "print('ENC=' + str(os.environ.get('PYTHONIOENCODING')))"
            ),
        ],
        env={"MY_EXTRA": "hello"},
    )
    assert res.exit_code == 0
    assert "SECRET=None" in res.stdout
    assert "super-secret-value" not in res.stdout
    assert "EXTRA=hello" in res.stdout
    assert "ENC=utf-8" in res.stdout


def test_local_runner_timeout_kills_process_tree(tmp_path: Path) -> None:
    pid_file = tmp_path / "child.pid"
    script = (
        "import subprocess, sys, time\n"
        "from pathlib import Path\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        f"Path({str(pid_file)!r}).write_text(str(child.pid), encoding='utf-8')\n"
        "time.sleep(60)\n"
    )
    runner = LocalRunner(tmp_path)
    timeout_s = 1.5
    start = time.monotonic()
    res = runner.run([sys.executable, "-c", script], timeout_s=timeout_s)
    elapsed = time.monotonic() - start

    assert res.timed_out is True
    assert res.exit_code == -1
    assert elapsed < timeout_s + 5.0

    # Wait briefly for OS process table to settle, then verify child is gone.
    assert pid_file.is_file()
    child_pid = int(pid_file.read_text(encoding="utf-8").strip())
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline and _is_pid_alive(child_pid):
        time.sleep(0.1)
    assert not _is_pid_alive(child_pid), f"child process {child_pid} survived timeout"


def test_local_runner_decodes_invalid_utf8_and_caps_output(tmp_path: Path) -> None:
    runner = LocalRunner(tmp_path)
    script = (
        "import sys\n"
        "sys.stdout.buffer.write(b'HEAD' + b'\\xff\\xfe' + b'x' * 250000 + b'TAIL')\n"
        "sys.stdout.buffer.flush()\n"
    )
    res = runner.run([sys.executable, "-c", script])
    assert res.exit_code == 0
    assert len(res.stdout) <= MAX_OUTPUT_CHARS
    assert res.stdout.startswith("HEAD\ufffd\ufffd")
    assert res.stdout.endswith("TAIL")
    assert "truncated" in res.stdout


def test_cap_output_edges() -> None:
    assert cap_output("short", limit=100) == "short"
    capped = cap_output("A" * 50 + "B" * 50, limit=60)
    assert len(capped) <= 60
    assert capped.startswith("A")
    assert capped.endswith("B")
    assert "truncated" in capped
    tiny = cap_output("abcdef", limit=3)
    assert tiny == "abc"
