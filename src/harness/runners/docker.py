"""Docker-isolated Runner for verification gates and commands."""

from __future__ import annotations

import contextlib
import os
import shutil
import subprocess
import threading
import time
import uuid
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath

from harness.contracts import CommandResult
from harness.image import docker_available, image_exists, image_name

MAX_OUTPUT_CHARS = 200_000
CONTAINER_NAME_PREFIX = "harness-run-"
CONTAINER_WORKSPACE = "/workspace"
CONTAINER_UID = 1000
CONTAINER_GID = 1000

_CLEANUP_BUDGET_S = 10.0
_ACL_SETUP_BUDGET_S = 3.0
_ACL_RESTORE_PER_DIR_S = 2.0
_ACL_STEP_CAP_S = 2.0
_KILL_STEP_CAP_S = 1.5
_DRAIN_STEP_CAP_S = 1.5
_WAIT_STEP_CAP_S = 1.0
_RM_STEP_CAP_S = 1.5


@dataclass
class _AclGrantState:
    saved_acl: str
    refcount: int = 1


# Coordinates overlapping runs on the same directory within a single Python process only
# (does not coordinate across separate OS processes).
_ACL_LOCK = threading.Lock()
_ACTIVE_ACL_GRANTS: dict[Path, _AclGrantState] = {}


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


def _owner(directory: Path) -> int:
    return directory.stat().st_uid


def _remaining_budget(deadline: float, cap_s: float) -> float:
    return min(cap_s, max(0.0, deadline - time.monotonic()))


def _append_harness_note(stderr_bytes: bytes, note: str) -> bytes:
    prefix = b"\n" if stderr_bytes and not stderr_bytes.endswith(b"\n") else b""
    return stderr_bytes + prefix + note.encode("utf-8") + b"\n"


def _acl_tool(
    argv: Sequence[str],
    stdin: str | None = None,
    *,
    timeout: float = _ACL_STEP_CAP_S,
) -> str | None:
    """Run ``getfacl``/``setfacl``; return stdout, or None if it is missing or fails."""
    if timeout <= 0:
        return None
    exe = shutil.which(argv[0])
    if exe is None:
        return None
    try:
        proc = subprocess.run(
            [exe, *argv[1:]],
            input=stdin,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return proc.stdout if proc.returncode == 0 else None


def _acl_entries(host_uid: int) -> str:
    # Access entry: container uid 1000 may write. Default entries: directories the
    # container creates inherit write access for the host uid, so the host can delete them.
    return f"u:{CONTAINER_UID}:rwx,d:u:{CONTAINER_UID}:rwx,d:u:{host_uid}:rwx"


def _acquire_dir_acl(directory: Path, host_uid: int, *, deadline: float) -> Path | None:
    """Grant uid 1000 write access to ``directory`` with in-process refcounting.

    Returns the resolved directory key if a reference was acquired, or ``None`` when
    the host user does not own ``directory``.
    """
    key = directory.resolve()
    with _ACL_LOCK:
        existing = _ACTIVE_ACL_GRANTS.get(key)
        if existing is not None and existing.refcount > 0:
            existing.refcount += 1
            return key

        try:
            owner = _owner(directory)
        except OSError as exc:
            raise SandboxError(f"Cannot read the owner of {directory}: {exc}") from exc
        if owner != host_uid:
            return None

        # No o+rwx fallback: it would open the workspace to every local user, and the host
        # still could not delete directories the container creates.
        if existing is not None:
            saved: str | None = existing.saved_acl
        else:
            get_timeout = _remaining_budget(deadline, _ACL_STEP_CAP_S)
            saved = _acl_tool(
                ["getfacl", "--absolute-names", str(directory)],
                timeout=get_timeout,
            )
        set_timeout = _remaining_budget(deadline, _ACL_STEP_CAP_S)
        if (
            saved is None
            or _acl_tool(
                ["setfacl", "-m", _acl_entries(host_uid), str(directory)],
                timeout=set_timeout,
            )
            is None
        ):
            raise SandboxError(
                f"Cannot give the container user (uid {CONTAINER_UID}) write access to "
                f"{directory}. On a Linux host whose uid is not {CONTAINER_UID}, the Docker "
                "runner needs POSIX ACLs: install the `acl` package (getfacl, setfacl) on a "
                "filesystem that supports them."
            )
        _ACTIVE_ACL_GRANTS[key] = _AclGrantState(saved_acl=saved, refcount=1)
        return key


def _release_dir_acl(key: Path, *, deadline: float) -> str | None:
    """Decrement the in-process refcount for ``key`` and restore its ACL when the last run exits."""
    with _ACL_LOCK:
        state = _ACTIVE_ACL_GRANTS.get(key)
        if state is None or state.refcount <= 0:
            return None
        state.refcount -= 1
        if state.refcount > 0:
            return None
        if not key.exists():
            _ACTIVE_ACL_GRANTS.pop(key, None)
            return None
        timeout = _remaining_budget(deadline, _ACL_RESTORE_PER_DIR_S)
        if timeout <= 0:
            # Keep the saved ACL until restore is actually attempted so a later run can
            # still restore the original ACL rather than saving the widened grant.
            return f"[harness] cleanup deadline exceeded before restoring ACL on {key}"
        try:
            restored = _acl_tool(
                ["setfacl", "--restore=-"],
                stdin=state.saved_acl,
                timeout=timeout,
            )
        finally:
            _ACTIVE_ACL_GRANTS.pop(key, None)
        if restored is None:
            if not key.exists():
                return None
            return f"[harness] failed to restore ACL on {key}"
        return None


@contextlib.contextmanager
def _container_write_access(
    workspace: Path,
    cwd: str,
    *,
    setup_deadline: float | None = None,
    restore_deadline: float | None = None,
    errors: list[str] | None = None,
) -> Iterator[int]:
    """Let container uid 1000 write into the mount for the duration of one run.

    Only needed on POSIX hosts whose uid is not 1000 (for example GitHub Actions,
    uid 1001). Adds POSIX ACL entries that name uid 1000 and the host uid only, and
    restores each directory's original ACL when the last overlapping run ends, giving
    each directory its own restore budget. Per-directory reference counting covers
    overlapping runs within one process only (not across separate OS processes).
    Directories the host user does not own are left alone.

    Yields the number of directories with an active ACL grant for this run.
    """
    geteuid = getattr(os, "geteuid", None)
    if not callable(geteuid) or geteuid() == CONTAINER_UID:
        yield 0
        return
    host_uid = int(geteuid())
    effective_setup_deadline = (
        setup_deadline if setup_deadline is not None else time.monotonic() + _ACL_SETUP_BUDGET_S
    )
    acquired: list[Path] = []
    try:
        for directory in _mount_dirs(workspace, cwd):
            key = _acquire_dir_acl(directory, host_uid, deadline=effective_setup_deadline)
            if key is not None:
                acquired.append(key)
        yield len(acquired)
    finally:
        dirs_to_release = list(reversed(acquired))
        effective_restore_deadline = (
            restore_deadline
            if restore_deadline is not None
            else time.monotonic() + len(dirs_to_release) * _ACL_RESTORE_PER_DIR_S
        )
        for idx, key in enumerate(dirs_to_release):
            remaining_after = len(dirs_to_release) - 1 - idx
            dir_deadline = effective_restore_deadline - remaining_after * _ACL_RESTORE_PER_DIR_S
            err = _release_dir_acl(key, deadline=dir_deadline)
            if err is not None and errors is not None:
                errors.append(err)


def _kill_container(container_name: str, *, deadline: float) -> None:
    """Send ``docker kill`` within the shared cleanup deadline."""
    timeout = _remaining_budget(deadline, _KILL_STEP_CAP_S)
    if timeout <= 0:
        return
    with contextlib.suppress(OSError, subprocess.TimeoutExpired):
        subprocess.run(
            ["docker", "kill", container_name],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
            check=False,
        )


def _remove_container(container_name: str, *, deadline: float) -> str | None:
    """Force-remove a container within ``deadline``; return an error note if removal failed."""
    timeout = _remaining_budget(deadline, _RM_STEP_CAP_S)
    if timeout <= 0:
        return f"[harness] cleanup deadline exceeded before removing container {container_name}"
    try:
        proc = subprocess.run(
            ["docker", "rm", "-f", container_name],
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return f"[harness] timed out removing container {container_name} (docker rm -f)"
    except OSError as exc:
        return f"[harness] failed to remove container {container_name}: {exc}"
    if proc.returncode == 0:
        return None
    err_text = _decode_and_cap(proc.stderr, limit=1000).strip()
    if "no such container" in err_text.lower():
        return None
    detail = err_text or f"exit code {proc.returncode}"
    return f"[harness] failed to remove container {container_name}: {detail}"


def _kill_and_remove_container(
    proc: subprocess.Popen[bytes],
    container_name: str,
    *,
    deadline: float,
) -> tuple[bytes | None, bytes | None, str | None]:
    """Kill and remove a timed-out container and reap ``proc`` under one shared deadline.

    Returns ``(stdout, stderr, cleanup_error)``. When the post-kill ``proc.communicate()``
    succeeds, ``stdout`` and ``stderr`` hold the full buffered outputs (replacing
    ``TimeoutExpired.stdout`` / ``stderr``). When draining times out or has no remaining
    budget, both are ``None`` so the caller keeps the pre-timeout partial output.
    """
    _kill_container(container_name, deadline=deadline)

    full_out: bytes | None = None
    full_err: bytes | None = None
    drain_timeout = _remaining_budget(deadline, _DRAIN_STEP_CAP_S)
    if drain_timeout > 0:
        try:
            out_chunk, err_chunk = proc.communicate(timeout=drain_timeout)
            full_out = out_chunk or b""
            full_err = err_chunk or b""
        except subprocess.TimeoutExpired:
            full_out = None
            full_err = None

    if full_out is None:
        proc.kill()
        wait_timeout = _remaining_budget(deadline, _WAIT_STEP_CAP_S)
        if wait_timeout > 0:
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.wait(timeout=wait_timeout)
        if proc.stdout is not None:
            proc.stdout.close()
        if proc.stderr is not None:
            proc.stderr.close()

    cleanup_error = _remove_container(container_name, deadline=deadline)
    return full_out, full_err, cleanup_error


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

        start = time.monotonic()
        overall_deadline = start + timeout_s + _CLEANUP_BUDGET_S
        setup_deadline = min(overall_deadline, start + _ACL_SETUP_BUDGET_S)
        restore_errors: list[str] = []

        with _container_write_access(
            self._workspace,
            cwd,
            setup_deadline=setup_deadline,
            restore_deadline=overall_deadline,
            errors=restore_errors,
        ) as acl_dir_count:
            docker_deadline = overall_deadline - acl_dir_count * _ACL_RESTORE_PER_DIR_S
            exit_code, stdout_bytes, stderr_bytes, timed_out = self._run_container(
                docker_argv,
                container_name,
                timeout_s=timeout_s,
                cleanup_deadline=docker_deadline,
            )

        for err in restore_errors:
            stderr_bytes = _append_harness_note(stderr_bytes, err)

        duration_s = time.monotonic() - start
        return CommandResult(
            argv=cmd,
            exit_code=exit_code,
            stdout=_decode_and_cap(stdout_bytes),
            stderr=_decode_and_cap(stderr_bytes),
            duration_s=duration_s,
            timed_out=timed_out,
        )

    def _run_container(
        self,
        docker_argv: list[str],
        container_name: str,
        *,
        timeout_s: float,
        cleanup_deadline: float,
    ) -> tuple[int, bytes, bytes, bool]:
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
        stdout_bytes = b""
        stderr_bytes = b""
        try:
            out_chunk, err_chunk = proc.communicate(timeout=timeout_s)
            stdout_bytes = out_chunk or b""
            stderr_bytes = err_chunk or b""
        except subprocess.TimeoutExpired as exc:
            timed_out = True
            stdout_bytes = exc.stdout if isinstance(exc.stdout, bytes) else b""
            stderr_bytes = exc.stderr if isinstance(exc.stderr, bytes) else b""
            full_out, full_err, cleanup_error = _kill_and_remove_container(
                proc,
                container_name,
                deadline=cleanup_deadline,
            )
            if full_out is not None:
                stdout_bytes = full_out
            if full_err is not None:
                stderr_bytes = full_err
            if cleanup_error:
                stderr_bytes = _append_harness_note(stderr_bytes, cleanup_error)

        exit_code = -1 if timed_out else (proc.returncode if proc.returncode is not None else -1)
        return exit_code, stdout_bytes, stderr_bytes, timed_out
