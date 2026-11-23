from __future__ import annotations

import contextlib
import os
import shutil
import subprocess
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path, PurePosixPath, PureWindowsPath

import pytest

from harness.contracts import CommandResult, Runner
from harness.runners import docker as docker_mod
from harness.runners.docker import (
    CONTAINER_NAME_PREFIX,
    MAX_OUTPUT_CHARS,
    DockerRunner,
    SandboxError,
    build_docker_argv,
    cap_output,
    format_host_path,
    resolve_container_cwd,
)


def test_docker_runner_implements_runner_protocol(tmp_path: Path) -> None:
    runner = DockerRunner(tmp_path, image="harness-gates:test")
    assert isinstance(runner, Runner)
    assert runner.workspace == tmp_path.resolve()
    assert runner.image == "harness-gates:test"
    assert runner.name_prefix == CONTAINER_NAME_PREFIX


def test_cap_output_and_decode() -> None:
    assert cap_output("short", limit=100) == "short"
    long_text = "A" * 100 + "B" * 200 + "C" * 100
    capped = cap_output(long_text, limit=120)
    assert len(capped) <= 120
    assert capped.startswith("A")
    assert capped.endswith("C")
    assert "[truncated " in capped

    assert cap_output("abcdef", limit=5) == "abcde"
    assert docker_mod._decode_and_cap(None) == ""
    assert docker_mod._decode_and_cap(b"hi\xff\r\nthere") == "hi\ufffd\nthere"


def test_format_host_path_windows_and_posix(tmp_path: Path) -> None:
    assert format_host_path(PurePosixPath("/tmp/work/repo")) == "/tmp/work/repo"
    assert (
        format_host_path(PureWindowsPath(r"C:\Users\alice\my workspace"))
        == r"C:\Users\alice\my workspace"
    )
    assert (
        format_host_path(PureWindowsPath(r"\\?\C:\Users\alice\workspace"))
        == r"C:\Users\alice\workspace"
    )
    assert (
        format_host_path(PureWindowsPath(r"\\?\UNC\server\share\workspace"))
        == r"\\server\share\workspace"
    )
    assert format_host_path(tmp_path) == str(tmp_path.resolve())

    with pytest.raises(ValueError, match="absolute"):
        format_host_path(PurePosixPath("relative/path"))
    with pytest.raises(ValueError, match="absolute"):
        format_host_path(PureWindowsPath(r"relative\path"))


def test_resolve_container_cwd_valid_and_escaping(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert resolve_container_cwd(".") == "/workspace"
    assert resolve_container_cwd("") == "/workspace"
    assert resolve_container_cwd("./") == "/workspace"
    assert resolve_container_cwd("src/pkg") == "/workspace/src/pkg"
    assert resolve_container_cwd(r"src\pkg") == "/workspace/src/pkg"
    assert resolve_container_cwd("a/b/../c") == "/workspace/a/c"
    assert resolve_container_cwd("sub", workspace=tmp_path) == "/workspace/sub"

    for bad in ("..", "../outside", "a/../../outside", "/etc", r"\Windows", r"C:\Windows"):
        with pytest.raises(ValueError, match="cwd"):
            resolve_container_cwd(bad)

    # Simulate a symlink inside workspace pointing outside workspace.
    outside = tmp_path.parent / "outside_escape_target"
    orig_resolve = Path.resolve

    def fake_resolve(self: Path, strict: bool = False) -> Path:
        if self.name == "escape_link":
            return outside
        return orig_resolve(self, strict=strict)

    monkeypatch.setattr(Path, "resolve", fake_resolve)
    with pytest.raises(ValueError, match="escapes workspace"):
        resolve_container_cwd("escape_link", workspace=tmp_path)


def test_build_docker_argv_defaults_posix() -> None:
    argv = build_docker_argv(
        ["python", "-c", "print(1)"],
        workspace=PurePosixPath("/home/user/ws"),
        image="harness-gates:local",
        container_name="harness-run-abc123",
    )
    assert argv[:5] == ["docker", "run", "--rm", "--name", "harness-run-abc123"]
    assert argv[5:7] == ["--network", "none"]
    assert "--cpus" in argv
    assert argv[argv.index("--cpus") + 1] == "1.0"
    assert argv[argv.index("--memory") + 1] == "1024m"
    assert argv[argv.index("--memory-swap") + 1] == "1024m"
    assert argv[argv.index("--pids-limit") + 1] == "256"
    assert argv[argv.index("--cap-drop") + 1] == "ALL"
    assert argv[argv.index("--security-opt") + 1] == "no-new-privileges"
    assert argv[argv.index("--user") + 1] == "1000:1000"
    assert argv[argv.index("-v") + 1] == "/home/user/ws:/workspace:rw"
    assert argv[argv.index("-w") + 1] == "/workspace"
    assert "-e" not in argv
    assert argv[-4:] == ["harness-gates:local", "python", "-c", "print(1)"]


def test_build_docker_argv_windows_path_and_options() -> None:
    argv = build_docker_argv(
        ["pytest", "-q"],
        workspace=PureWindowsPath(r"C:\Users\dev\my project"),
        image="custom:tag",
        container_name="harness-run-win1",
        cwd=r"tests\unit",
        env={"A": "1", "EMPTY": ""},
        cpus=2.5,
        memory_mb=512,
        pids_limit=64,
        network=True,
    )
    assert "--network" not in argv
    assert argv[argv.index("--cpus") + 1] == "2.5"
    assert argv[argv.index("--memory") + 1] == "512m"
    assert argv[argv.index("--memory-swap") + 1] == "512m"
    assert argv[argv.index("--pids-limit") + 1] == "64"
    assert argv[argv.index("-v") + 1] == r"C:\Users\dev\my project:/workspace:rw"
    assert argv[argv.index("-w") + 1] == "/workspace/tests/unit"
    env_pairs = [argv[i + 1] for i, tok in enumerate(argv) if tok == "-e"]
    assert env_pairs == ["A=1", "EMPTY="]
    assert argv[-3:] == ["custom:tag", "pytest", "-q"]


def test_build_docker_argv_and_init_validation(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="argv"):
        build_docker_argv([], workspace=tmp_path, image="img", container_name="c1")
    with pytest.raises(ValueError, match="cpus"):
        build_docker_argv(["ls"], workspace=tmp_path, image="img", container_name="c1", cpus=0)
    with pytest.raises(ValueError, match="memory_mb"):
        build_docker_argv(["ls"], workspace=tmp_path, image="img", container_name="c1", memory_mb=0)
    with pytest.raises(ValueError, match="pids_limit"):
        build_docker_argv(
            ["ls"], workspace=tmp_path, image="img", container_name="c1", pids_limit=0
        )
    with pytest.raises(ValueError, match="Invalid environment variable"):
        build_docker_argv(
            ["ls"],
            workspace=tmp_path,
            image="img",
            container_name="c1",
            env={"BAD=KEY": "1"},
        )

    with pytest.raises(ValueError, match="cpus"):
        DockerRunner(tmp_path, cpus=0)
    with pytest.raises(ValueError, match="memory_mb"):
        DockerRunner(tmp_path, memory_mb=-1)
    with pytest.raises(ValueError, match="pids_limit"):
        DockerRunner(tmp_path, pids_limit=0)

    runner = DockerRunner(tmp_path, image="img:1")
    with pytest.raises(ValueError, match="argv"):
        runner.run([])
    with pytest.raises(ValueError, match="timeout_s"):
        runner.run(["echo", "hi"], timeout_s=0)


def test_sandbox_error_when_docker_or_image_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner = DockerRunner(tmp_path, image="missing:img")

    monkeypatch.setattr(docker_mod, "docker_available", lambda: False)
    with pytest.raises(SandboxError, match="harness image build"):
        runner.run(["echo", "hi"])

    monkeypatch.setattr(docker_mod, "docker_available", lambda: True)
    monkeypatch.setattr(docker_mod, "image_exists", lambda _name: False)
    with pytest.raises(SandboxError, match="harness image build") as exc_info:
        runner.run(["echo", "hi"])
    assert "missing:img" in str(exc_info.value)

    monkeypatch.setattr(docker_mod, "image_exists", lambda _name: True)
    monkeypatch.setattr(
        docker_mod, "_container_write_access", lambda *_a, **_kw: contextlib.nullcontext(0)
    )

    def raise_oserror(*_a: object, **_kw: object) -> object:
        raise OSError("cannot exec docker")

    monkeypatch.setattr(subprocess, "Popen", raise_oserror)
    with pytest.raises(SandboxError, match="harness image build"):
        runner.run(["echo", "hi"])


def test_timeout_cleanup_calls_kill_and_rm(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    runner = DockerRunner(tmp_path, image="img:1")
    monkeypatch.setattr(docker_mod, "docker_available", lambda: True)
    monkeypatch.setattr(docker_mod, "image_exists", lambda _name: True)
    monkeypatch.setattr(
        docker_mod, "_container_write_access", lambda *_a, **_kw: contextlib.nullcontext(0)
    )

    cleanup_cmds: list[list[str]] = []

    class FakeProc:
        def __init__(self) -> None:
            self.returncode: int | None = None
            self.stdout = None
            self.stderr = None
            self.killed = False
            self._calls = 0

        def communicate(self, timeout: float | None = None) -> tuple[bytes, bytes]:
            self._calls += 1
            if self._calls == 1:
                raise subprocess.TimeoutExpired(["docker"], timeout or 1, output=b"partial")
            raise subprocess.TimeoutExpired(["docker"], timeout or 1)

        def kill(self) -> None:
            self.killed = True

        def wait(self, timeout: float | None = None) -> int:
            return -9

    fake_proc = FakeProc()
    monkeypatch.setattr(subprocess, "Popen", lambda *_a, **_kw: fake_proc)

    def fake_run(cmd: list[str], **_kw: object) -> subprocess.CompletedProcess[bytes]:
        cleanup_cmds.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    monkeypatch.setattr(subprocess, "run", fake_run)

    res = runner.run(["sleep", "60"], timeout_s=0.5)
    assert res.timed_out is True
    assert res.exit_code == -1
    assert res.stdout == "partial"
    assert res.stderr == ""
    assert fake_proc.killed is True
    assert any(cmd[:2] == ["docker", "kill"] for cmd in cleanup_cmds)
    assert any(cmd[:3] == ["docker", "rm", "-f"] for cmd in cleanup_cmds)


def test_timeout_cleanup_bounded_under_stalled_daemon(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner = DockerRunner(tmp_path, image="img:1")
    monkeypatch.setattr(docker_mod, "docker_available", lambda: True)
    monkeypatch.setattr(docker_mod, "image_exists", lambda _name: True)
    monkeypatch.setattr(
        docker_mod, "_container_write_access", lambda *_a, **_kw: contextlib.nullcontext(0)
    )

    clock = 100.0

    def fake_monotonic() -> float:
        return clock

    monkeypatch.setattr(time, "monotonic", fake_monotonic)

    class StalledProc:
        def __init__(self) -> None:
            self.returncode: int | None = None
            self.stdout = None
            self.stderr = None
            self.killed = False

        def communicate(self, timeout: float | None = None) -> tuple[bytes, bytes]:
            nonlocal clock
            assert timeout is not None
            clock += timeout
            raise subprocess.TimeoutExpired(["docker"], timeout)

        def kill(self) -> None:
            self.killed = True

        def wait(self, timeout: float | None = None) -> int:
            nonlocal clock
            assert timeout is not None
            clock += timeout
            raise subprocess.TimeoutExpired(["docker"], timeout)

    stalled_proc = StalledProc()
    monkeypatch.setattr(subprocess, "Popen", lambda *_a, **_kw: stalled_proc)

    def stalled_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        nonlocal clock
        timeout = kwargs.get("timeout")
        assert isinstance(timeout, float)
        clock += timeout
        raise subprocess.TimeoutExpired(cmd, timeout)

    monkeypatch.setattr(subprocess, "run", stalled_run)

    res = runner.run(["sleep", "60"], timeout_s=2.0)
    assert res.timed_out is True
    assert res.exit_code == -1
    assert stalled_proc.killed is True
    assert res.duration_s < 15.0
    assert "timed out removing container" in res.stderr


def test_timeout_cleanup_reports_rm_failure_and_ignores_already_gone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    runner = DockerRunner(tmp_path, image="img:1")
    monkeypatch.setattr(docker_mod, "docker_available", lambda: True)
    monkeypatch.setattr(docker_mod, "image_exists", lambda _name: True)
    monkeypatch.setattr(
        docker_mod, "_container_write_access", lambda *_a, **_kw: contextlib.nullcontext(0)
    )

    class TimeoutThenDrainProc:
        def __init__(self) -> None:
            self.returncode: int | None = None
            self.stdout = None
            self.stderr = None
            self._calls = 0

        def communicate(self, timeout: float | None = None) -> tuple[bytes, bytes]:
            self._calls += 1
            if self._calls == 1:
                raise subprocess.TimeoutExpired(["docker"], timeout or 1, stderr=b"busy")
            return (b"", b"busy")

        def kill(self) -> None:
            pass

        def wait(self, timeout: float | None = None) -> int:
            return -9

    monkeypatch.setattr(subprocess, "Popen", lambda *_a, **_kw: TimeoutThenDrainProc())

    # 1) rm -f fails on an existing container -> reported in stderr
    def rm_fails(cmd: list[str], **_kw: object) -> subprocess.CompletedProcess[bytes]:
        if cmd[:2] == ["docker", "rm"]:
            return subprocess.CompletedProcess(
                cmd, 1, b"", b"Error response from daemon: permission denied"
            )
        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    monkeypatch.setattr(subprocess, "run", rm_fails)
    res_fail = runner.run(["sleep", "60"], timeout_s=0.5)
    assert res_fail.timed_out is True
    assert "failed to remove container" in res_fail.stderr
    assert "permission denied" in res_fail.stderr

    # 2) rm -f fails because --rm already removed it -> not treated as an error
    def rm_missing(cmd: list[str], **_kw: object) -> subprocess.CompletedProcess[bytes]:
        if cmd[:2] == ["docker", "rm"]:
            return subprocess.CompletedProcess(
                cmd, 1, b"", b"Error response from daemon: No such container: harness-run-x"
            )
        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    monkeypatch.setattr(subprocess, "run", rm_missing)
    res_gone = runner.run(["sleep", "60"], timeout_s=0.5)
    assert res_gone.timed_out is True
    assert "failed to remove" not in res_gone.stderr
    assert res_gone.stderr == "busy"

    # 3) rm -f raises OSError -> reported in stderr
    def rm_oserror(cmd: list[str], **_kw: object) -> subprocess.CompletedProcess[bytes]:
        if cmd[:2] == ["docker", "rm"]:
            raise OSError("docker binary vanished")
        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    monkeypatch.setattr(subprocess, "run", rm_oserror)
    res_os = runner.run(["sleep", "60"], timeout_s=0.5)
    assert "failed to remove container" in res_os.stderr
    assert "docker binary vanished" in res_os.stderr

    # 4) cleanup deadline exhausted before rm -f -> reported in stderr without calling rm
    clock = 10.0

    def fake_monotonic() -> float:
        return clock

    monkeypatch.setattr(time, "monotonic", fake_monotonic)
    rm_called = False

    def kill_exhausts_budget(cmd: list[str], **_kw: object) -> subprocess.CompletedProcess[bytes]:
        nonlocal clock, rm_called
        if cmd[:2] == ["docker", "kill"]:
            clock += docker_mod._CLEANUP_BUDGET_S + 1.0
        elif cmd[:2] == ["docker", "rm"]:
            rm_called = True
        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    monkeypatch.setattr(subprocess, "run", kill_exhausts_budget)
    res_exhausted = runner.run(["sleep", "60"], timeout_s=0.5)
    assert rm_called is False
    assert "cleanup deadline exceeded" in res_exhausted.stderr


def test_docker_enforcement_tests_reject_docker_startup_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Verify the network, memory and /etc tests fail on Docker exit 125 or wrong errors."""

    def fake_startup_error(
        self: DockerRunner,
        argv: Sequence[str],
        *,
        cwd: str = ".",
        timeout_s: float = 60.0,
        env: Mapping[str, str] | None = None,
    ) -> CommandResult:
        if list(argv) == ["whoami"]:
            return CommandResult(("whoami",), 0, "agent\n", "", 0.01)
        return CommandResult(("python",), 125, "", "docker: Error response from daemon", 0.01)

    monkeypatch.setattr(DockerRunner, "run", fake_startup_error)
    with pytest.raises(AssertionError):
        test_container_no_network_by_default(tmp_path)
    with pytest.raises(AssertionError):
        test_container_memory_limit_kills_allocation(tmp_path)
    with pytest.raises(AssertionError):
        test_container_runs_as_agent_and_cannot_write_etc(tmp_path)

    # Also verify the memory test rejects a regular Python exception (exit 1) instead of OOM kill.
    def fake_python_error(
        self: DockerRunner,
        argv: Sequence[str],
        *,
        cwd: str = ".",
        timeout_s: float = 60.0,
        env: Mapping[str, str] | None = None,
    ) -> CommandResult:
        return CommandResult(("python",), 1, "alloc-start\n", "ValueError: oops\n", 0.01)

    monkeypatch.setattr(DockerRunner, "run", fake_python_error)
    with pytest.raises(AssertionError):
        test_container_memory_limit_kills_allocation(tmp_path)


@pytest.mark.docker
def test_container_imports_four_tools(tmp_path: Path) -> None:
    runner = DockerRunner(tmp_path)
    res = runner.run(["python", "-c", "import atheris, hypothesis, pytest, mypy; print('ok')"])
    assert res.exit_code == 0, res.stderr
    assert res.timed_out is False
    assert res.stdout.strip() == "ok"


@pytest.mark.docker
def test_container_no_network_by_default(tmp_path: Path) -> None:
    runner = DockerRunner(tmp_path)
    script = (
        "import socket; "
        "print('container-started', flush=True); "
        "s = socket.create_connection(('1.1.1.1', 80), timeout=3); "
        "s.close()"
    )
    res = runner.run(["python", "-c", script], timeout_s=15.0)
    assert res.timed_out is False
    assert res.exit_code != 125, res.stderr
    assert res.exit_code == 1, res.stderr
    assert "container-started" in res.stdout
    assert "Network is unreachable" in res.stderr


@pytest.mark.docker
def test_container_timeout_kills_and_removes_container(tmp_path: Path) -> None:
    runner = DockerRunner(tmp_path)
    res = runner.run(["python", "-c", "import time; time.sleep(60)"], timeout_s=2.0)
    assert res.timed_out is True
    assert res.exit_code == -1
    assert res.duration_s < 15.0

    ps = subprocess.run(
        [
            "docker",
            "ps",
            "-a",
            "--filter",
            f"name={runner.name_prefix}",
            "--format",
            "{{.Names}}",
        ],
        capture_output=True,
        text=True,
        timeout=15,
        check=True,
    )
    leftover = [line.strip() for line in ps.stdout.splitlines() if line.strip()]
    assert leftover == []


@pytest.mark.docker
def test_container_memory_limit_kills_allocation(tmp_path: Path) -> None:
    runner = DockerRunner(tmp_path, memory_mb=64)
    script = (
        "print('alloc-start', flush=True)\n"
        "chunks = []\n"
        "for _ in range(100):\n"
        "    chunks.append(bytearray(b'x' * (1024 * 1024)))\n"
        "print(len(chunks))\n"
    )
    res = runner.run(["python", "-c", script], timeout_s=30.0)
    assert res.timed_out is False
    assert res.exit_code != 125, res.stderr
    assert res.exit_code == 137, (res.stdout, res.stderr)
    assert "alloc-start" in res.stdout
    assert "Traceback" not in res.stderr


@pytest.mark.docker
def test_container_workspace_mount_and_host_delete(tmp_path: Path) -> None:
    sub = tmp_path / "subdir"
    sub.mkdir()
    runner = DockerRunner(tmp_path)

    write_cmd = (
        "from pathlib import Path; Path('created.txt').write_text('hello host', encoding='utf-8')"
    )
    res = runner.run(["python", "-c", write_cmd])
    assert res.exit_code == 0, res.stderr
    created = tmp_path / "created.txt"
    assert created.read_text(encoding="utf-8") == "hello host"
    created.unlink()
    assert not created.exists()

    res_sub = runner.run(
        [
            "python",
            "-c",
            "from pathlib import Path; Path('nested.txt').write_text('in sub', encoding='utf-8')",
        ],
        cwd="subdir",
    )
    assert res_sub.exit_code == 0, res_sub.stderr
    nested = sub / "nested.txt"
    assert nested.read_text(encoding="utf-8") == "in sub"
    nested.unlink()
    assert not nested.exists()


@pytest.mark.docker
def test_container_runs_as_agent_and_cannot_write_etc(tmp_path: Path) -> None:
    runner = DockerRunner(tmp_path)

    who = runner.run(["whoami"])
    assert who.exit_code == 0, who.stderr
    assert who.stdout.strip() == "agent"

    etc_script = (
        "print('etc-check', flush=True); open('/etc/harness_write_test', 'w').write('nope')"
    )
    etc = runner.run(["python", "-c", etc_script])
    assert etc.timed_out is False
    assert etc.exit_code != 125, etc.stderr
    assert etc.exit_code == 1, etc.stderr
    assert "etc-check" in etc.stdout
    assert "PermissionError" in etc.stderr


@pytest.mark.docker
def test_container_env_isolation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HARNESS_HOST_SECRET_DO_NOT_LEAK", "top-secret-value")
    runner = DockerRunner(tmp_path)
    script = (
        "import os; print(os.environ.get('A'), os.environ.get('HARNESS_HOST_SECRET_DO_NOT_LEAK'))"
    )
    res = runner.run(["python", "-c", script], env={"A": "1"})
    assert res.exit_code == 0, res.stderr
    assert res.stdout.strip() == "1 None"


@pytest.mark.docker
def test_container_output_cap_and_utf8_replace(tmp_path: Path) -> None:
    runner = DockerRunner(tmp_path)
    script = "import sys; sys.stdout.buffer.write(b'\\xff' + b'a' * 210000)"
    res = runner.run(["python", "-c", script])
    assert res.exit_code == 0, res.stderr
    assert len(res.stdout) <= MAX_OUTPUT_CHARS
    assert res.stdout.startswith("\ufffd")
    assert "[truncated " in res.stdout


class _FakeAcl:
    """Stands in for getfacl/setfacl and the directory owner in the mount helpers."""

    def __init__(self, owner: int, getfacl_ok: bool = True, setfacl_ok: bool = True) -> None:
        self.owner = owner
        self.getfacl_ok = getfacl_ok
        self.setfacl_ok = setfacl_ok
        self.calls: list[tuple[list[str], str | None]] = []

    def install(self, monkeypatch: pytest.MonkeyPatch, host_uid: int) -> None:
        monkeypatch.setattr(os, "geteuid", lambda: host_uid, raising=False)
        monkeypatch.setattr(docker_mod, "_owner", lambda d: self.owner)
        monkeypatch.setattr(docker_mod, "_acl_tool", self._acl_tool)

    def _acl_tool(
        self,
        argv: list[str],
        stdin: str | None = None,
        *,
        timeout: float = 2.0,
    ) -> str | None:
        self.calls.append((list(argv), stdin))
        if argv[0] == "getfacl":
            return f"# file: {argv[-1]}\nuser::rwx\n" if self.getfacl_ok else None
        return "" if self.setfacl_ok else None


def test_write_access_noop_when_host_uid_is_container_uid(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    acl = _FakeAcl(owner=1000)
    acl.install(monkeypatch, host_uid=1000)
    with docker_mod._container_write_access(tmp_path, "."):
        pass
    assert acl.calls == []


def test_write_access_noop_without_geteuid(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    acl = _FakeAcl(owner=1001)
    acl.install(monkeypatch, host_uid=1001)
    monkeypatch.delattr(os, "geteuid", raising=False)
    with docker_mod._container_write_access(tmp_path, "."):
        pass
    assert acl.calls == []


def test_write_access_grants_uid_1000_and_restores_saved_acl(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "sub").mkdir()
    acl = _FakeAcl(owner=1001)
    acl.install(monkeypatch, host_uid=1001)
    with docker_mod._container_write_access(tmp_path, "sub"):
        assert len(acl.calls) == 4
    root, sub = str(tmp_path), str(tmp_path / "sub")
    assert acl.calls[:4] == [
        (["getfacl", "--absolute-names", root], None),
        (["setfacl", "-m", "u:1000:rwx,d:u:1000:rwx,d:u:1001:rwx", root], None),
        (["getfacl", "--absolute-names", sub], None),
        (["setfacl", "-m", "u:1000:rwx,d:u:1000:rwx,d:u:1001:rwx", sub], None),
    ]
    # Restore in reverse order, each from the exact ACL saved for that directory.
    assert acl.calls[4:] == [
        (["setfacl", "--restore=-"], f"# file: {sub}\nuser::rwx\n"),
        (["setfacl", "--restore=-"], f"# file: {root}\nuser::rwx\n"),
    ]


def test_write_access_restores_acl_when_run_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    acl = _FakeAcl(owner=1001)
    acl.install(monkeypatch, host_uid=1001)
    with pytest.raises(RuntimeError), docker_mod._container_write_access(tmp_path, "."):
        raise RuntimeError("boom")
    assert acl.calls[-1][0] == ["setfacl", "--restore=-"]


def test_write_access_skips_dirs_owned_by_someone_else(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    acl = _FakeAcl(owner=0)
    acl.install(monkeypatch, host_uid=1001)
    with docker_mod._container_write_access(tmp_path, "."):
        pass
    assert acl.calls == []


@pytest.mark.parametrize(("getfacl_ok", "setfacl_ok"), [(False, True), (True, False)])
def test_write_access_without_acl_support_raises_and_never_opens_to_others(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, getfacl_ok: bool, setfacl_ok: bool
) -> None:
    acl = _FakeAcl(owner=1001, getfacl_ok=getfacl_ok, setfacl_ok=setfacl_ok)
    acl.install(monkeypatch, host_uid=1001)
    mode_before = tmp_path.stat().st_mode
    with (
        pytest.raises(SandboxError, match="install the `acl` package"),
        docker_mod._container_write_access(tmp_path, "."),
    ):
        pass
    assert tmp_path.stat().st_mode == mode_before


def test_write_access_raises_sandbox_error_when_owner_unreadable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(os, "geteuid", lambda: 1001, raising=False)

    def fail(directory: Path) -> int:
        raise OSError("gone")

    monkeypatch.setattr(docker_mod, "_owner", fail)
    with (
        pytest.raises(SandboxError, match="Cannot read the owner"),
        docker_mod._container_write_access(tmp_path, "."),
    ):
        pass


def test_acl_tool_missing_failing_or_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shutil, "which", lambda name: None)
    assert docker_mod._acl_tool(["setfacl", "-m", "u:1000:rwx", "x"]) is None

    monkeypatch.setattr(shutil, "which", lambda name: f"/usr/bin/{name}")
    seen: list[tuple[list[str], object]] = []

    def fake_run(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        seen.append((argv, kwargs.get("input")))
        return subprocess.CompletedProcess(argv, 1 if "bad" in argv else 0, stdout="acl\n")

    monkeypatch.setattr(subprocess, "run", fake_run)
    assert docker_mod._acl_tool(["getfacl", "ok"]) == "acl\n"
    assert docker_mod._acl_tool(["setfacl", "--restore=-"], stdin="saved") == "acl\n"
    assert docker_mod._acl_tool(["setfacl", "bad"]) is None
    assert seen[0] == (["/usr/bin/getfacl", "ok"], None)
    assert seen[1] == (["/usr/bin/setfacl", "--restore=-"], "saved")

    def raise_os(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
        raise OSError("no exec")

    monkeypatch.setattr(subprocess, "run", raise_os)
    assert docker_mod._acl_tool(["getfacl", "ok"]) is None


def test_owner_of_real_dir(tmp_path: Path) -> None:
    assert docker_mod._owner(tmp_path) == tmp_path.stat().st_uid


def test_timeout_and_acl_share_one_deadline_and_duration_includes_acl(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When Docker and ACL tools both stall, total time stays < 15s and duration_s measures all."""
    runner = DockerRunner(tmp_path, image="img:1")
    monkeypatch.setattr(docker_mod, "docker_available", lambda: True)
    monkeypatch.setattr(docker_mod, "image_exists", lambda _name: True)
    monkeypatch.setattr(os, "geteuid", lambda: 1001, raising=False)
    monkeypatch.setattr(docker_mod, "_owner", lambda _d: 1001)
    monkeypatch.setattr(shutil, "which", lambda name: f"/usr/bin/{name}")

    start_clock = 100.0
    clock = start_clock

    def fake_monotonic() -> float:
        return clock

    monkeypatch.setattr(time, "monotonic", fake_monotonic)

    class StalledProc:
        def __init__(self) -> None:
            self.returncode: int | None = None
            self.stdout = None
            self.stderr = None
            self.killed = False

        def communicate(self, timeout: float | None = None) -> tuple[bytes, bytes]:
            nonlocal clock
            assert timeout is not None
            clock += timeout
            raise subprocess.TimeoutExpired(["docker"], timeout)

        def kill(self) -> None:
            self.killed = True

        def wait(self, timeout: float | None = None) -> int:
            nonlocal clock
            assert timeout is not None
            clock += timeout
            raise subprocess.TimeoutExpired(["docker"], timeout)

    stalled_proc = StalledProc()
    monkeypatch.setattr(subprocess, "Popen", lambda *_a, **_kw: stalled_proc)

    def fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[object]:
        nonlocal clock
        timeout = kwargs.get("timeout")
        assert isinstance(timeout, float)
        exe_name = Path(cmd[0]).name
        # ACL setup succeeds slowly (0.5s each) so duration_s must include setup time.
        if exe_name == "getfacl":
            clock += 0.5
            return subprocess.CompletedProcess(cmd, 0, f"# file: {cmd[-1]}\nuser::rwx\n", "")
        if exe_name == "setfacl" and "-m" in cmd:
            clock += 0.5
            return subprocess.CompletedProcess(cmd, 0, "", "")
        # Docker cleanup and ACL restore all stall for their full timeout.
        clock += timeout
        raise subprocess.TimeoutExpired(cmd, timeout)

    monkeypatch.setattr(subprocess, "run", fake_run)

    res = runner.run(["sleep", "60"], timeout_s=2.0)
    elapsed = clock - start_clock
    assert res.timed_out is True
    assert res.exit_code == -1
    assert stalled_proc.killed is True
    assert elapsed < 15.0
    assert res.duration_s == pytest.approx(elapsed)
    assert "timed out removing container" in res.stderr
    assert "failed to restore ACL" in res.stderr
    assert docker_mod._ACTIVE_ACL_GRANTS == {}


def test_overlapping_runs_refcount_acl_and_restore_original(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Overlapping runs A and B save once, keep B's grant when A exits, and restore when B exits."""
    monkeypatch.setattr(os, "geteuid", lambda: 1001, raising=False)
    monkeypatch.setattr(docker_mod, "_owner", lambda _d: 1001)

    key = str(tmp_path)
    original_acl = f"# file: {key}\nuser::rwx\nuser:1000:r-x\ndefault:user:1001:r-x\n"
    acl_state: dict[str, str] = {key: original_acl}
    calls: list[list[str]] = []

    def stateful_acl_tool(
        argv: Sequence[str],
        stdin: str | None = None,
        *,
        timeout: float = 2.0,
    ) -> str | None:
        calls.append(list(argv))
        if argv[0] == "getfacl":
            return acl_state[argv[-1]]
        if argv[0] == "setfacl" and "-m" in argv:
            target = argv[-1]
            acl_state[target] = acl_state[target] + f"GRANT:{argv[2]}\n"
            return ""
        if argv[0] == "setfacl" and "--restore=-" in argv:
            assert stdin is not None
            first_line = stdin.splitlines()[0]
            target = first_line.removeprefix("# file: ")
            acl_state[target] = stdin
            return ""
        return None

    monkeypatch.setattr(docker_mod, "_acl_tool", stateful_acl_tool)

    # Sequential overlap: start A, start B, finish A before B, finish B.
    ctx_a = docker_mod._container_write_access(tmp_path, ".")
    ctx_b = docker_mod._container_write_access(tmp_path, ".")

    assert ctx_a.__enter__() == 1
    assert "GRANT:" in acl_state[key]
    assert len(calls) == 2

    assert ctx_b.__enter__() == 1
    assert len(calls) == 2  # B reuses A's active grant; does not re-save or re-grant.

    ctx_a.__exit__(None, None, None)
    assert "GRANT:" in acl_state[key]  # A must not revoke B's active grant.
    assert len(calls) == 2

    ctx_b.__exit__(None, None, None)
    assert acl_state[key] == original_acl  # B restores the original pre-A ACL.
    assert len(calls) == 3
    assert docker_mod._ACTIVE_ACL_GRANTS == {}

    # Multi-threaded overlap forced with events: fails reliably if _ACL_LOCK is removed.
    calls.clear()
    t1_in_getfacl = threading.Event()
    t2_entered_getfacl = threading.Event()
    inside_barrier = threading.Barrier(2)
    getfacl_calls = 0

    def racing_acl_tool(
        argv: Sequence[str],
        stdin: str | None = None,
        *,
        timeout: float = 2.0,
    ) -> str | None:
        nonlocal getfacl_calls
        if argv[0] == "getfacl":
            getfacl_calls += 1
            if getfacl_calls == 1:
                t1_in_getfacl.set()
                # Without _ACL_LOCK, thread 2 enters getfacl during this window and sets
                # t2_entered_getfacl immediately. With _ACL_LOCK, thread 2 blocks on the lock.
                t2_entered_getfacl.wait(timeout=0.15)
            else:
                t2_entered_getfacl.set()
        return stateful_acl_tool(argv, stdin=stdin, timeout=timeout)

    monkeypatch.setattr(docker_mod, "_acl_tool", racing_acl_tool)

    def worker() -> None:
        with docker_mod._container_write_access(tmp_path, "."):
            inside_barrier.wait(timeout=5.0)
            assert "GRANT:" in acl_state[key]

    t1 = threading.Thread(target=worker)
    t2 = threading.Thread(target=worker)
    t1.start()
    assert t1_in_getfacl.wait(timeout=5.0)
    t2.start()
    t1.join(timeout=5.0)
    t2.join(timeout=5.0)
    assert not t1.is_alive()
    assert not t2.is_alive()
    assert not t2_entered_getfacl.is_set()
    assert getfacl_calls == 1
    assert acl_state[key] == original_acl
    assert len(calls) == 3
    assert docker_mod._ACTIVE_ACL_GRANTS == {}


def test_nested_cwd_slow_child_restore_does_not_starve_root_restore(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With cwd='sub', child restore has its own budget and cannot starve the root restore."""
    sub = tmp_path / "sub"
    sub.mkdir()
    runner = DockerRunner(tmp_path, image="img:1")
    monkeypatch.setattr(docker_mod, "docker_available", lambda: True)
    monkeypatch.setattr(docker_mod, "image_exists", lambda _name: True)
    monkeypatch.setattr(os, "geteuid", lambda: 1001, raising=False)
    monkeypatch.setattr(docker_mod, "_owner", lambda _d: 1001)
    monkeypatch.setattr(shutil, "which", lambda name: f"/usr/bin/{name}")

    root_key = str(tmp_path.resolve())
    sub_key = str(sub.resolve())
    orig_root = f"# file: {root_key}\nuser::rwx\nuser:1000:r-x\n"
    orig_sub = f"# file: {sub_key}\nuser::rwx\ndefault:user:1001:r-x\n"
    acl_state: dict[str, str] = {root_key: orig_root, sub_key: orig_sub}

    start_clock = 200.0
    clock = start_clock
    monkeypatch.setattr(time, "monotonic", lambda: clock)

    class StalledProc:
        def __init__(self) -> None:
            self.returncode: int | None = None
            self.stdout = None
            self.stderr = None
            self.killed = False

        def communicate(self, timeout: float | None = None) -> tuple[bytes, bytes]:
            nonlocal clock
            assert timeout is not None
            clock += timeout
            raise subprocess.TimeoutExpired(["docker"], timeout)

        def kill(self) -> None:
            self.killed = True

        def wait(self, timeout: float | None = None) -> int:
            nonlocal clock
            assert timeout is not None
            clock += timeout
            raise subprocess.TimeoutExpired(["docker"], timeout)

    monkeypatch.setattr(subprocess, "Popen", lambda *_a, **_kw: StalledProc())

    def make_fake_run(*, sub_stalls: bool) -> Callable[..., subprocess.CompletedProcess[object]]:
        def fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[object]:
            nonlocal clock
            timeout = kwargs.get("timeout")
            assert isinstance(timeout, float)
            exe_name = Path(cmd[0]).name
            if exe_name == "getfacl":
                target = str(Path(cmd[-1]).resolve())
                return subprocess.CompletedProcess(cmd, 0, acl_state[target], "")
            if exe_name == "setfacl" and "-m" in cmd:
                target = str(Path(cmd[-1]).resolve())
                acl_state[target] = acl_state[target] + f"GRANT:{cmd[2]}\n"
                return subprocess.CompletedProcess(cmd, 0, "", "")
            if exe_name == "setfacl" and "--restore=-" in cmd:
                stdin = kwargs.get("input")
                assert isinstance(stdin, str)
                target = str(Path(stdin.splitlines()[0].removeprefix("# file: ")).resolve())
                if target == sub_key and sub_stalls:
                    clock += timeout
                    raise subprocess.TimeoutExpired(cmd, timeout)
                if timeout < 1.5:
                    clock += timeout
                    raise subprocess.TimeoutExpired(cmd, timeout)
                clock += 1.5
                acl_state[target] = stdin
                return subprocess.CompletedProcess(cmd, 0, "", "")
            clock += timeout
            raise subprocess.TimeoutExpired(cmd, timeout)

        return fake_run

    # Case A: both restores take 1.5s after stalled Docker cleanup -> both succeed, total < 15s.
    monkeypatch.setattr(subprocess, "run", make_fake_run(sub_stalls=False))
    res = runner.run(["sleep", "60"], cwd="sub", timeout_s=2.0)
    elapsed = clock - start_clock
    assert res.timed_out is True
    assert elapsed < 15.0
    assert res.duration_s == pytest.approx(elapsed)
    assert acl_state[sub_key] == orig_sub
    assert acl_state[root_key] == orig_root
    assert "failed to restore ACL" not in res.stderr
    assert docker_mod._ACTIVE_ACL_GRANTS == {}

    # Case B: child restore stalls completely -> root still gets its own budget and restores.
    start_clock = clock
    monkeypatch.setattr(subprocess, "run", make_fake_run(sub_stalls=True))
    res_child_stall = runner.run(["sleep", "60"], cwd="sub", timeout_s=2.0)
    elapsed_b = clock - start_clock
    assert res_child_stall.timed_out is True
    assert elapsed_b < 15.0
    assert res_child_stall.duration_s == pytest.approx(elapsed_b)
    assert acl_state[root_key] == orig_root
    err_lines = res_child_stall.stderr.splitlines()
    assert f"[harness] failed to restore ACL on {sub_key}" in err_lines
    assert f"[harness] failed to restore ACL on {root_key}" not in err_lines
    assert docker_mod._ACTIVE_ACL_GRANTS == {}

    # Case C: restore deadline already expired -> saved ACL is kept until restore is attempted,
    # so a subsequent run restores the original ACL rather than the widened grant.
    acl_state[root_key] = orig_root
    restore_errs: list[str] = []
    with docker_mod._container_write_access(
        tmp_path,
        ".",
        setup_deadline=clock + 5.0,
        restore_deadline=clock - 1.0,
        errors=restore_errs,
    ):
        assert "GRANT:" in acl_state[root_key]
    assert any("cleanup deadline exceeded before restoring ACL" in e for e in restore_errs)
    assert tmp_path.resolve() in docker_mod._ACTIVE_ACL_GRANTS
    assert docker_mod._ACTIVE_ACL_GRANTS[tmp_path.resolve()].saved_acl == orig_root

    # Next run reuses the preserved original ACL and restores it cleanly.
    with docker_mod._container_write_access(
        tmp_path,
        ".",
        setup_deadline=clock + 5.0,
        restore_deadline=clock + 5.0,
    ):
        assert "GRANT:" in acl_state[root_key]
    assert acl_state[root_key] == orig_root
    assert docker_mod._ACTIVE_ACL_GRANTS == {}


def test_failed_acl_restore_reported_in_stderr_unless_dir_gone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Failed ACL restore appends a [harness] note unless the directory no longer exists."""
    runner = DockerRunner(tmp_path, image="img:1")
    monkeypatch.setattr(docker_mod, "docker_available", lambda: True)
    monkeypatch.setattr(docker_mod, "image_exists", lambda _name: True)
    monkeypatch.setattr(os, "geteuid", lambda: 1001, raising=False)
    monkeypatch.setattr(docker_mod, "_owner", lambda _d: 1001)

    class OkProc:
        def __init__(self, on_run: object = None) -> None:
            self.returncode = 0
            self.stdout = None
            self.stderr = None
            self._on_run = on_run

        def communicate(self, timeout: float | None = None) -> tuple[bytes, bytes]:
            if callable(self._on_run):
                self._on_run()
            return (b"ok\n", b"")

    def restore_fails(
        argv: Sequence[str],
        stdin: str | None = None,
        *,
        timeout: float = 2.0,
    ) -> str | None:
        if argv[0] == "getfacl":
            return f"# file: {argv[-1]}\nuser::rwx\n"
        if argv[0] == "setfacl" and "-m" in argv:
            return ""
        # Restore fails.
        return None

    monkeypatch.setattr(docker_mod, "_acl_tool", restore_fails)
    monkeypatch.setattr(subprocess, "Popen", lambda *_a, **_kw: OkProc())

    res = runner.run(["echo", "ok"])
    assert res.exit_code == 0
    assert "[harness] failed to restore ACL" in res.stderr
    assert str(tmp_path.resolve()) in res.stderr

    # If the container deletes a subdirectory, ACL restore stays silent for the gone dir.
    # Exact-path matching ensures the test fails if missing-directory guards are removed.
    sub = tmp_path / "ephemeral"
    sub.mkdir()
    root_resolved = str(tmp_path.resolve())
    restored_paths: list[str] = []

    def restore_exact_path(
        argv: Sequence[str],
        stdin: str | None = None,
        *,
        timeout: float = 2.0,
    ) -> str | None:
        if argv[0] == "getfacl":
            return f"# file: {argv[-1]}\nuser::rwx\n"
        if argv[0] == "setfacl" and "-m" in argv:
            return ""
        assert stdin is not None
        target = str(Path(stdin.splitlines()[0].removeprefix("# file: ")).resolve())
        restored_paths.append(target)
        if target == root_resolved:
            return ""
        return None

    monkeypatch.setattr(docker_mod, "_acl_tool", restore_exact_path)
    monkeypatch.setattr(subprocess, "Popen", lambda *_a, **_kw: OkProc(on_run=lambda: sub.rmdir()))

    res_gone = runner.run(["rmdir", "ephemeral"], cwd="ephemeral")
    assert res_gone.exit_code == 0
    assert res_gone.stderr == ""
    assert restored_paths == [root_resolved]


def test_timeout_second_communicate_does_not_duplicate_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A successful post-timeout communicate replaces exc.stdout/stderr without doubling prefix."""
    runner = DockerRunner(tmp_path, image="img:1")
    monkeypatch.setattr(docker_mod, "docker_available", lambda: True)
    monkeypatch.setattr(docker_mod, "image_exists", lambda _name: True)
    monkeypatch.setattr(
        docker_mod, "_container_write_access", lambda *_a, **_kw: contextlib.nullcontext(0)
    )
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda cmd, **_kw: subprocess.CompletedProcess(cmd, 0, b"", b""),
    )

    class FullRetryProc:
        """Mimics CPython Popen.communicate(): retry returns full buffered stdout/stderr."""

        def __init__(self, retry_times_out: bool) -> None:
            self.returncode: int | None = None
            self.stdout = None
            self.stderr = None
            self._retry_times_out = retry_times_out
            self._calls = 0

        def communicate(self, timeout: float | None = None) -> tuple[bytes, bytes]:
            self._calls += 1
            if self._calls == 1:
                raise subprocess.TimeoutExpired(
                    ["docker"],
                    timeout or 1,
                    output=b"prefix\n",
                    stderr=b"err-prefix\n",
                )
            if self._retry_times_out:
                raise subprocess.TimeoutExpired(["docker"], timeout or 1)
            return (b"prefix\ntail\n", b"err-prefix\nerr-tail\n")

        def kill(self) -> None:
            pass

        def wait(self, timeout: float | None = None) -> int:
            return -9

    monkeypatch.setattr(subprocess, "Popen", lambda *_a, **_kw: FullRetryProc(False))
    res_retry_ok = runner.run(["sleep", "60"], timeout_s=0.5)
    assert res_retry_ok.timed_out is True
    assert res_retry_ok.stdout == "prefix\ntail\n"
    assert res_retry_ok.stderr == "err-prefix\nerr-tail\n"

    monkeypatch.setattr(subprocess, "Popen", lambda *_a, **_kw: FullRetryProc(True))
    res_retry_timeout = runner.run(["sleep", "60"], timeout_s=0.5)
    assert res_retry_timeout.timed_out is True
    assert res_retry_timeout.stdout == "prefix\n"
    assert res_retry_timeout.stderr == "err-prefix\n"


@pytest.mark.docker
def test_container_created_tree_is_removable_by_host(tmp_path: Path) -> None:
    runner = DockerRunner(tmp_path)
    script = (
        "from pathlib import Path; d = Path('made/by/container'); d.mkdir(parents=True); "
        "(d / 'f.txt').write_text('x', encoding='utf-8')"
    )
    res = runner.run(["python", "-c", script])
    assert res.exit_code == 0, res.stderr
    assert (tmp_path / "made" / "by" / "container" / "f.txt").is_file()
    shutil.rmtree(tmp_path / "made")
    assert not (tmp_path / "made").exists()
