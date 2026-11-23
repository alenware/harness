"""Host subprocess Runner for tests and local checks."""

from __future__ import annotations

import contextlib
import os
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from pathlib import Path

from harness.contracts import CommandResult

MAX_OUTPUT_CHARS = 200_000

_MINIMAL_ENV_KEYS: tuple[str, ...] = (
    "PATH",
    "SYSTEMROOT",
    "TEMP",
    "TMP",
    "HOME",
    "USERPROFILE",
)


def cap_output(text: str, limit: int = MAX_OUTPUT_CHARS) -> str:
    """Cap ``text`` at ``limit`` characters, keeping head and tail with a cut marker."""
    if len(text) <= limit:
        return text
    template = "\n... [truncated {omitted} chars] ...\n"
    max_marker_len = len(template.format(omitted=len(text)))
    if limit <= max_marker_len:
        return text[:limit]
    keep = limit - max_marker_len
    head_len = keep // 2
    tail_len = keep - head_len
    omitted = len(text) - head_len - tail_len
    marker = template.format(omitted=omitted)
    tail = text[-tail_len:] if tail_len else ""
    return f"{text[:head_len]}{marker}{tail}"


def _decode_and_cap(data: bytes | None, limit: int = MAX_OUTPUT_CHARS) -> str:
    if not data:
        return ""
    text = data.decode("utf-8", errors="replace").replace("\r\n", "\n")
    return cap_output(text, limit=limit)


def _minimal_env(extra: Mapping[str, str] | None) -> dict[str, str]:
    env: dict[str, str] = {}
    for key in _MINIMAL_ENV_KEYS:
        value = os.environ.get(key)
        if value is not None:
            env[key] = value
    env["PYTHONIOENCODING"] = "utf-8"
    if extra:
        env.update(extra)
    return env


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    class _WinJob:
        """Windows Job Object that terminates a process and all its descendants."""

        def __init__(self) -> None:
            self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            self._kernel32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
            self._kernel32.CreateJobObjectW.restype = wintypes.HANDLE
            self._kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
            self._kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
            self._kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
            self._kernel32.TerminateJobObject.restype = wintypes.BOOL
            self._kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
            self._kernel32.CloseHandle.restype = wintypes.BOOL
            handle = self._kernel32.CreateJobObjectW(None, None)
            self._handle: int | None = int(handle) if handle else None

        def assign(self, process_handle: int) -> bool:
            return bool(
                self._handle
                and self._kernel32.AssignProcessToJobObject(self._handle, process_handle)
            )

        def terminate(self) -> bool:
            return bool(self._handle and self._kernel32.TerminateJobObject(self._handle, 1))

        def close(self) -> None:
            if self._handle:
                self._kernel32.CloseHandle(self._handle)
                self._handle = None


def _kill_process_tree(
    proc: subprocess.Popen[bytes],
    win_job: object | None = None,
) -> None:
    if sys.platform == "win32":
        terminated = False
        if isinstance(win_job, _WinJob):
            terminated = win_job.terminate()
        if not terminated:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
                timeout=5,
            )
        with contextlib.suppress(OSError):
            proc.kill()
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except PermissionError:
            proc.kill()


class LocalRunner:
    """Runner that executes commands as local host subprocesses."""

    def __init__(self, workspace: Path) -> None:
        self._workspace = workspace.resolve()

    @property
    def workspace(self) -> Path:
        return self._workspace

    def _resolve_cwd(self, cwd: str) -> Path:
        target = (self._workspace / cwd).resolve()
        if not target.is_relative_to(self._workspace):
            raise ValueError(f"cwd {cwd!r} escapes workspace {self._workspace}")
        return target

    def run(
        self,
        argv: Sequence[str],
        *,
        cwd: str = ".",
        timeout_s: float = 60.0,
        env: Mapping[str, str] | None = None,
    ) -> CommandResult:
        if not argv:
            raise ValueError("argv must not be empty")
        cmd = tuple(argv)
        run_cwd = self._resolve_cwd(cwd)
        proc_env = _minimal_env(env)
        # Resolve executable against proc_env PATH so Windows venv launchers win over
        # the calling process's base Python directory (CreateProcess search order).
        resolved_exe = shutil.which(cmd[0], path=proc_env.get("PATH"))
        exec_argv = [resolved_exe, *cmd[1:]] if resolved_exe is not None else list(cmd)
        start = time.monotonic()

        win_job: object | None = None
        if sys.platform == "win32":
            proc = subprocess.Popen(
                exec_argv,
                cwd=run_cwd,
                env=proc_env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
            )
            job = _WinJob()
            # CPython exposes the Win32 HANDLE as _handle on Popen.
            proc_handle = getattr(proc, "_handle", None)
            if isinstance(proc_handle, int) and job.assign(proc_handle):
                win_job = job
            else:
                job.close()
        else:
            proc = subprocess.Popen(
                exec_argv,
                cwd=run_cwd,
                env=proc_env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                start_new_session=True,
            )

        timed_out = False
        stdout_bytes: bytes | None = b""
        stderr_bytes: bytes | None = b""
        try:
            stdout_bytes, stderr_bytes = proc.communicate(timeout=timeout_s)
        except subprocess.TimeoutExpired as exc:
            timed_out = True
            stdout_bytes = exc.stdout if isinstance(exc.stdout, bytes) else b""
            stderr_bytes = exc.stderr if isinstance(exc.stderr, bytes) else b""
            _kill_process_tree(proc, win_job)
            try:
                tail_out, tail_err = proc.communicate(timeout=2.0)
                if tail_out:
                    stdout_bytes = (stdout_bytes or b"") + tail_out
                if tail_err:
                    stderr_bytes = (stderr_bytes or b"") + tail_err
            except subprocess.TimeoutExpired:
                if proc.stdout is not None:
                    proc.stdout.close()
                if proc.stderr is not None:
                    proc.stderr.close()
                proc.kill()
                proc.wait(timeout=2.0)
        finally:
            if sys.platform == "win32" and isinstance(win_job, _WinJob):
                win_job.close()

        duration_s = time.monotonic() - start
        exit_code = -1 if timed_out else (proc.returncode if proc.returncode is not None else -1)
        return CommandResult(
            argv=cmd,
            exit_code=exit_code,
            stdout=_decode_and_cap(stdout_bytes),
            stderr=_decode_and_cap(stderr_bytes),
            duration_s=duration_s,
            timed_out=timed_out,
        )
