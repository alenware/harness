"""Docker-isolated Runner for verification gates and commands."""

from __future__ import annotations

import contextlib
import os
import shutil
import stat
import subprocess
import time
import uuid
from collections.abc import Callable, Iterator, Mapping, Sequence
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath

from harness.contracts import CommandResult
from harness.image import docker_available, image_exists, image_name

MAX_OUTPUT_CHARS = 200_000
CONTAINER_NAME_PREFIX = "harness-run-"
CONTAINER_WORKSPACE = "/workspace"
CONTAINER_UID = 1000
CONTAINER_GID = 1000

_CLEANUP_TIMEOUT_S = 10.0


class SandboxError(RuntimeError):
    """Raised when Docker or the configured sandbox image is unavailable."""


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


def format_host_path(workspace: PurePath) -> str:
    """Format a host workspace path (POSIX or Windows) for Docker bind mounts."""
    if isinstance(workspace, Path):
        raw = str(workspace.resolve())
    else:
        if not workspace.is_absolute():
            raise ValueError(f"workspace path must be absolute: {workspace}")
        raw = str(workspace)
    # Strip Windows extended-length path prefixes that Docker Desktop rejects.
    if raw.startswith("\\\\?\\UNC\\"):
        return "\\\\" + raw[8:]
    if raw.startswith("\\\\?\\"):
        return raw[4:]
    return raw


def resolve_container_cwd(cwd: str, workspace: Path | None = None) -> str:
    """Validate a workspace-relative ``cwd`` and return the corresponding container path."""
    if (
        cwd.startswith(("/", "\\"))
        or PurePosixPath(cwd).is_absolute()
        or PureWindowsPath(cwd).is_absolute()
    ):
        raise ValueError(f"cwd {cwd!r} must be relative to workspace")

    parts: list[str] = []
    for segment in cwd.replace("\\", "/").split("/"):
        if segment in ("", "."):
            continue
        if segment == "..":
            if not parts:
                raise ValueError(f"cwd {cwd!r} escapes workspace")
            parts.pop()
        else:
            parts.append(segment)

    if workspace is not None:
        ws_root = workspace.resolve()
        target = (ws_root.joinpath(*parts)).resolve() if parts else ws_root
        if not target.is_relative_to(ws_root):
            raise ValueError(f"cwd {cwd!r} escapes workspace {ws_root}")

    if not parts:
        return CONTAINER_WORKSPACE
    return f"{CONTAINER_WORKSPACE}/{'/'.join(parts)}"


def build_docker_argv(
    argv: Sequence[str],
    *,
    workspace: PurePath,
    image: str,
    container_name: str,
    cwd: str = ".",
    env: Mapping[str, str] | None = None,
    cpus: float = 1.0,
    memory_mb: int = 1024,
    pids_limit: int = 256,
    network: bool = False,
) -> list[str]:
    """Construct the ``docker run`` argument vector without starting a container."""
    if not argv:
        raise ValueError("argv must not be empty")
    if cpus <= 0:
        raise ValueError(f"cpus must be positive, got {cpus}")
    if memory_mb <= 0:
        raise ValueError(f"memory_mb must be positive, got {memory_mb}")
    if pids_limit <= 0:
        raise ValueError(f"pids_limit must be positive, got {pids_limit}")

    host_workspace = format_host_path(workspace)
    concrete_ws = workspace if isinstance(workspace, Path) else None
    container_cwd = resolve_container_cwd(cwd, workspace=concrete_ws)

    cmd: list[str] = [
        "docker",
        "run",
        "--rm",
        "--name",
        container_name,
    ]
    if not network:
        cmd.extend(["--network", "none"])
    mem = f"{memory_mb}m"
    cmd.extend(
        [
            "--cpus",
            str(cpus),
            "--memory",
            mem,
            "--memory-swap",
            mem,
            "--pids-limit",
            str(pids_limit),
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges",
            "--user",
            f"{CONTAINER_UID}:{CONTAINER_GID}",
            "-v",
            f"{host_workspace}:{CONTAINER_WORKSPACE}:rw",
            "-w",
            container_cwd,
        ]
    )
    if env:
        for key, value in env.items():
            if not key or "=" in key:
                raise ValueError(f"Invalid environment variable name: {key!r}")
            # Always pass KEY=VALUE so Docker never inherits values from the host env.
            cmd.extend(["-e", f"{key}={value}"])
    cmd.append(image)
    cmd.extend(argv)
    return cmd


def _mount_dirs(workspace: Path, cwd: str) -> list[Path]:
    """Return the mounted workspace and, if it exists, the run's cwd inside it."""
    dirs = [workspace]
    rel_parts = [p for p in cwd.replace("\\", "/").split("/") if p not in ("", ".")]
    if rel_parts:
        sub = workspace.joinpath(*rel_parts)
        if sub.is_dir():
            dirs.append(sub)
    return dirs


def _owner_and_mode(directory: Path) -> tuple[int, int]:
    st = directory.stat()
    return st.st_uid, stat.S_IMODE(st.st_mode)


def _set_mode(directory: Path, mode: int) -> None:
    directory.chmod(mode)


def _setfacl(args: Sequence[str]) -> bool:
    """Run ``setfacl`` with ``args``; return False if it is missing or fails."""
    exe = shutil.which("setfacl")
    if exe is None:
        return False
    try:
        proc = subprocess.run(
            [exe, *args],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=_CLEANUP_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return proc.returncode == 0


def _acl_entries(host_uid: int) -> str:
    # Access entry: container uid 1000 may write. Default entries: directories the
    # container creates inherit write access for the host uid, so the host can delete them.
    return f"u:{CONTAINER_UID}:rwx,d:u:{CONTAINER_UID}:rwx,d:u:{host_uid}:rwx"


def _acl_removal(host_uid: int) -> str:
    return f"u:{CONTAINER_UID},d:u:{CONTAINER_UID},d:u:{host_uid}"


@contextlib.contextmanager
def _container_write_access(workspace: Path, cwd: str) -> Iterator[None]:
    """Let container uid 1000 write into the mount for the duration of one run.

    Only needed on POSIX hosts whose uid is not 1000 (for example GitHub Actions,
    uid 1001). Prefers a POSIX ACL entry that names uid 1000 alone; if ACLs are not
    available, adds o+rwx. Either grant is removed when the run ends. Directories the
    host user does not own are left alone.
    """
    geteuid = getattr(os, "geteuid", None)
    if not callable(geteuid) or geteuid() == CONTAINER_UID:
        yield
        return
    host_uid = int(geteuid())
    restores: list[Callable[[], None]] = []
    try:
        for directory in _mount_dirs(workspace, cwd):
            restores.append(_grant_dir(directory, host_uid))
        yield
    finally:
        for restore in reversed(restores):
            restore()


def _grant_dir(directory: Path, host_uid: int) -> Callable[[], None]:
    """Grant uid 1000 write access to ``directory``; return a function that undoes it."""
    try:
        owner, mode = _owner_and_mode(directory)
    except OSError as exc:
        raise SandboxError(f"Cannot read permissions of {directory}: {exc}") from exc
    if owner != host_uid:
        return _noop

    if _setfacl(["-m", _acl_entries(host_uid), str(directory)]):

        def remove_acl() -> None:
            # The command may have deleted the directory; nothing left to undo then.
            _setfacl(["-x", _acl_removal(host_uid), str(directory)])

        return remove_acl

    if (mode & 0o007) == 0o007:
        return _noop
    try:
        _set_mode(directory, mode | 0o007)
    except OSError as exc:
        raise SandboxError(
            f"Cannot give the container user write access to {directory}: {exc}"
        ) from exc

    def restore_mode() -> None:
        # The command may have deleted the directory; nothing left to undo then.
        with contextlib.suppress(OSError):
            _set_mode(directory, mode)

    return restore_mode


def _noop() -> None:
    return None


def _kill_and_remove_container(container_name: str) -> None:
    """Stop and remove a container by name, ignoring errors if already gone."""
    for subcmd in (["docker", "kill", container_name], ["docker", "rm", "-f", container_name]):
        with contextlib.suppress(OSError, subprocess.TimeoutExpired):
            subprocess.run(
                subcmd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=_CLEANUP_TIMEOUT_S,
                check=False,
            )


class DockerRunner:
    """Runner that executes each command in a fresh, isolated Docker container."""

    def __init__(
        self,
        workspace: Path,
        image: str | None = None,
        cpus: float = 1.0,
        memory_mb: int = 1024,
        pids_limit: int = 256,
        network: bool = False,
    ) -> None:
        if cpus <= 0:
            raise ValueError(f"cpus must be positive, got {cpus}")
        if memory_mb <= 0:
            raise ValueError(f"memory_mb must be positive, got {memory_mb}")
        if pids_limit <= 0:
            raise ValueError(f"pids_limit must be positive, got {pids_limit}")
        self._workspace = workspace.resolve()
        self._image = image if image is not None else image_name()
        self._cpus = cpus
        self._memory_mb = memory_mb
        self._pids_limit = pids_limit
        self._network = network
        self._name_prefix = CONTAINER_NAME_PREFIX

    @property
    def workspace(self) -> Path:
        return self._workspace

    @property
    def image(self) -> str:
        return self._image

    @property
    def name_prefix(self) -> str:
        return self._name_prefix

    def _new_container_name(self) -> str:
        return f"{self._name_prefix}{uuid.uuid4().hex[:12]}"

    def build_argv(
        self,
        argv: Sequence[str],
        *,
        cwd: str = ".",
        env: Mapping[str, str] | None = None,
        container_name: str | None = None,
    ) -> list[str]:
        """Build the ``docker run`` argv for ``argv`` against this runner's workspace."""
        return build_docker_argv(
            argv,
            workspace=self._workspace,
            image=self._image,
            container_name=container_name or self._new_container_name(),
            cwd=cwd,
            env=env,
            cpus=self._cpus,
            memory_mb=self._memory_mb,
            pids_limit=self._pids_limit,
            network=self._network,
        )

    def _ensure_ready(self) -> None:
        if not docker_available():
            raise SandboxError(
                "Docker is not installed or the Docker daemon is not running. "
                "Start Docker and run `harness image build`."
            )
        if not image_exists(self._image):
            raise SandboxError(
                f"Docker image {self._image!r} is not available locally. "
                "Run `harness image build` to build it."
            )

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
        if timeout_s <= 0:
            raise ValueError(f"timeout_s must be positive, got {timeout_s}")

        cmd = tuple(argv)
        container_name = self._new_container_name()
        docker_argv = self.build_argv(
            cmd,
            cwd=cwd,
            env=env,
            container_name=container_name,
        )
        self._ensure_ready()
        with _container_write_access(self._workspace, cwd):
            return self._run_container(cmd, docker_argv, container_name, timeout_s)

    def _run_container(
        self,
        cmd: tuple[str, ...],
        docker_argv: list[str],
        container_name: str,
        timeout_s: float,
    ) -> CommandResult:
        start = time.monotonic()
        try:
            proc = subprocess.Popen(
                docker_argv,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
        except OSError as exc:
            raise SandboxError(
                f"Failed to start Docker container: {exc}. Run `harness image build`."
            ) from exc

        timed_out = False
        stdout_bytes: bytes | None = b""
        stderr_bytes: bytes | None = b""
        try:
            stdout_bytes, stderr_bytes = proc.communicate(timeout=timeout_s)
        except subprocess.TimeoutExpired as exc:
            timed_out = True
            stdout_bytes = exc.stdout if isinstance(exc.stdout, bytes) else b""
            stderr_bytes = exc.stderr if isinstance(exc.stderr, bytes) else b""
            _kill_and_remove_container(container_name)
            try:
                tail_out, tail_err = proc.communicate(timeout=5.0)
                if tail_out:
                    stdout_bytes = (stdout_bytes or b"") + tail_out
                if tail_err:
                    stderr_bytes = (stderr_bytes or b"") + tail_err
            except subprocess.TimeoutExpired:
                proc.kill()
                with contextlib.suppress(subprocess.TimeoutExpired):
                    proc.wait(timeout=2.0)
                if proc.stdout is not None:
                    proc.stdout.close()
                if proc.stderr is not None:
                    proc.stderr.close()
            # Ensure no container remains after docker run client finishes.
            _kill_and_remove_container(container_name)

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
