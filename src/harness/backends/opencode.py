"""opencode v2 backend driven via ``opencode run --format json``."""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from harness.contracts import Budget, StopReason, Task, Turn, Usage
from harness.opencode_events import (
    ParsedStream,
    SessionExportSummary,
    StepFinishEvent,
    StepStartEvent,
    TextEvent,
    ToolUseEvent,
    parse_event_stream,
    parse_session_export,
)

logger = logging.getLogger(__name__)

TRAJECTORY_FILENAME = "trajectory.jsonl"
SESSION_EXPORT_FILENAME = "session-export.json"
WARNINGS_FILENAME = "warnings.jsonl"

DEFAULT_EXECUTABLE = "opencode"
EXECUTABLE_ENV_VAR = "HARNESS_OPENCODE_EXECUTABLE"
DEFAULT_AGENT = "builder"
DEFAULT_EXPORT_TIMEOUT_S = 30.0

_WINDOWS_SHIM_SUFFIXES: frozenset[str] = frozenset({".cmd", ".bat", ".ps1"})

_MAX_STDERR_BYTES = 64 * 1024
_MAX_ERROR_LINES = 20
_MAX_ERROR_CHARS = 2_000
_TEMPLATE_PROTECTED_GLOBS: tuple[str, ...] = (
    ".harness/**",
    "opencode.jsonc",
    ".opencode/**",
)
_COLLISION_PATHS: tuple[str, ...] = (
    "AGENTS.md",
    "opencode.jsonc",
    ".opencode",
)
_STEPS_FRONTMATTER_RE = re.compile(r"(?m)^steps:\s*\d+\s*$")


class TemplateCollisionError(ValueError):
    """Raised when a workspace already contains files that collide with the template."""


class ExecutableResolutionError(FileNotFoundError):
    """Raised when an executable resolves to an unusable Windows shim."""


def default_template_dir() -> Path:
    """Return the repository's ``opencode/`` template directory."""
    return Path(__file__).resolve().parents[3] / "opencode"


def _strip_jsonc_comments(text: str) -> str:
    """Strip ``//`` and ``/* ... */`` comments outside JSON string literals."""
    out: list[str] = []
    i = 0
    length = len(text)
    in_string = False
    escaped = False

    while i < length:
        ch = text[i]
        if in_string:
            out.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            i += 1
            continue

        if ch == '"':
            in_string = True
            out.append(ch)
            i += 1
            continue

        if ch == "/" and i + 1 < length and text[i + 1] == "/":
            i += 2
            while i < length and text[i] != "\n":
                i += 1
            continue

        if ch == "/" and i + 1 < length and text[i + 1] == "*":
            i += 2
            while i + 1 < length and not (text[i] == "*" and text[i + 1] == "/"):
                i += 1
            i = min(length, i + 2)
            continue

        out.append(ch)
        i += 1

    return "".join(out)


def _normalize_glob(pattern: str) -> str:
    return pattern.replace("\\", "/").strip()


def _dedupe_globs(globs: Sequence[str]) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for raw in globs:
        norm = _normalize_glob(raw)
        if norm and norm not in seen:
            seen.add(norm)
            ordered.append(norm)
    return ordered


def _check_template_collisions(workspace: Path) -> None:
    collisions = [
        rel
        for rel in _COLLISION_PATHS
        if (workspace / rel).exists() or (workspace / rel).is_symlink()
    ]
    if collisions:
        joined = ", ".join(collisions)
        raise TemplateCollisionError(
            f"Workspace contains colliding path(s) incompatible with opencode template: {joined}"
        )


def _remove_path_no_follow(path: Path) -> None:
    """Remove ``path`` without traversing symlinks or Windows directory junctions."""
    if path.is_symlink():
        path.unlink()
    elif path.is_junction():
        path.rmdir()
    elif path.is_dir():
        shutil.rmtree(path)
    elif path.exists():
        path.unlink()


def _prepare_write_target(workspace: Path, path: Path) -> None:
    """Ensure parent directories inside ``workspace`` exist and ``path`` is writable."""
    rel_parts = path.relative_to(workspace).parts
    current = workspace
    for part in rel_parts[:-1]:
        current = current / part
        if (
            current.is_symlink()
            or current.is_junction()
            or (current.exists() and not current.is_dir())
        ):
            _remove_path_no_follow(current)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink() or path.is_junction() or path.is_dir():
        _remove_path_no_follow(path)


def _has_symlink_component(workspace: Path, target: Path) -> bool:
    current = workspace
    for part in target.relative_to(workspace).parts:
        current = current / part
        if current.is_symlink() or current.is_junction():
            return True
    return False


def _list_template_files(workspace: Path) -> list[str]:
    """List files under ``.opencode/`` and ``opencode.jsonc`` without following symlinks."""
    found: list[str] = []
    config_path = workspace / "opencode.jsonc"
    if config_path.is_symlink() or config_path.is_junction() or config_path.exists():
        found.append("opencode.jsonc")
    dot_opencode = workspace / ".opencode"
    if dot_opencode.is_symlink() or dot_opencode.is_junction() or dot_opencode.is_file():
        found.append(".opencode")
    elif dot_opencode.is_dir():
        for dirpath, dirnames, filenames in os.walk(dot_opencode, followlinks=False):
            base = Path(dirpath)
            for dname in list(dirnames):
                dpath = base / dname
                if dpath.is_symlink() or dpath.is_junction():
                    found.append(dpath.relative_to(workspace).as_posix())
                    dirnames.remove(dname)
            for fname in filenames:
                fpath = base / fname
                found.append(fpath.relative_to(workspace).as_posix())
    return sorted(found)


def _hash_template_files(workspace: Path, written: Sequence[Path]) -> dict[str, str]:
    hashes: dict[str, str] = {}
    for file_path in written:
        rel = file_path.relative_to(workspace).as_posix()
        hashes[rel] = hashlib.sha256(file_path.read_bytes()).hexdigest()
    return hashes


def _find_tampered_template_files(
    workspace: Path,
    expected_hashes: Mapping[str, str],
) -> list[str]:
    tampered: set[str] = set()
    for rel, expected in expected_hashes.items():
        target = workspace / rel
        if _has_symlink_component(workspace, target) or not target.is_file():
            tampered.add(rel)
            continue
        try:
            actual = hashlib.sha256(target.read_bytes()).hexdigest()
        except OSError:
            tampered.add(rel)
            continue
        if actual != expected:
            tampered.add(rel)
    for rel in _list_template_files(workspace):
        if rel not in expected_hashes:
            tampered.add(rel)
    return sorted(tampered)


def render_opencode_template(
    workspace: Path,
    *,
    protected: Sequence[str] = (),
    max_steps: int = 40,
    template_dir: Path | None = None,
    allow_existing: bool = False,
) -> list[Path]:
    """Render the ``opencode/`` template files into ``workspace``.

    Raises :class:`TemplateCollisionError` if ``allow_existing`` is ``False`` and
    ``workspace`` already contains ``AGENTS.md``, ``opencode.jsonc``, or ``.opencode``.
    """
    src_dir = (template_dir if template_dir is not None else default_template_dir()).resolve()
    if not src_dir.is_dir():
        raise FileNotFoundError(f"opencode template directory does not exist: {src_dir}")

    if not allow_existing:
        _check_template_collisions(workspace)

    template_config_path = src_dir / "opencode.template.jsonc"
    if not template_config_path.is_file():
        raise FileNotFoundError(f"Missing opencode config template: {template_config_path}")

    raw_config = json.loads(_strip_jsonc_comments(template_config_path.read_text(encoding="utf-8")))
    if not isinstance(raw_config, dict):
        raise ValueError("opencode.template.jsonc must contain a JSON object")

    permissions = raw_config.get("permissions")
    if not isinstance(permissions, list):
        raise ValueError("opencode.template.jsonc must define 'permissions' as a list")

    existing_edit_denies: set[str] = {
        str(rule.get("resource", ""))
        for rule in permissions
        if isinstance(rule, dict) and rule.get("action") == "edit" and rule.get("effect") == "deny"
    }

    normalized_protected = _dedupe_globs(protected)
    for glob in normalized_protected:
        if glob not in existing_edit_denies:
            permissions.append({"action": "edit", "resource": glob, "effect": "deny"})
            existing_edit_denies.add(glob)

    mcp_section = raw_config.setdefault("mcp", {})
    if isinstance(mcp_section, dict):
        servers = mcp_section.setdefault("servers", {})
        if isinstance(servers, dict):
            gates_server = servers.get("gates")
            if isinstance(gates_server, dict):
                gates_server["disabled"] = True

    effective_steps = max(1, int(max_steps))
    protected_block = (
        "\n".join(f"- `{rule}`" for rule in normalized_protected)
        if normalized_protected
        else "- (none configured)"
    )

    builder_src = src_dir / ".opencode" / "agents" / "builder.md"
    if not builder_src.is_file():
        raise FileNotFoundError(f"Missing opencode builder agent template: {builder_src}")
    builder_text = (
        builder_src.read_text(encoding="utf-8")
        .replace("{{STEPS}}", str(effective_steps))
        .replace("{{PROTECTED_RULES}}", protected_block)
    )

    plugin_src = src_dir / ".opencode" / "plugins" / "protect.ts"
    plugin_text: str | None = None
    if plugin_src.is_file():
        plugin_globs = _dedupe_globs([*_TEMPLATE_PROTECTED_GLOBS, *normalized_protected])
        plugin_text = plugin_src.read_text(encoding="utf-8").replace(
            "__PROTECTED_EDIT_GLOBS__", json.dumps(plugin_globs)
        )

    if allow_existing:
        # Remove any extra files/dirs added under .opencode/ without touching anything outside it.
        _remove_path_no_follow(workspace / ".opencode")

    written: list[Path] = []
    dest_config = workspace / "opencode.jsonc"
    if allow_existing:
        _prepare_write_target(workspace, dest_config)
    dest_config.write_bytes((json.dumps(raw_config, indent=2) + "\n").encode("utf-8"))
    written.append(dest_config)

    builder_dest = workspace / ".opencode" / "agents" / "builder.md"
    if allow_existing:
        _prepare_write_target(workspace, builder_dest)
    else:
        builder_dest.parent.mkdir(parents=True, exist_ok=True)
    builder_dest.write_bytes(builder_text.encode("utf-8"))
    written.append(builder_dest)

    if plugin_text is not None:
        plugin_dest = workspace / ".opencode" / "plugins" / "protect.ts"
        if allow_existing:
            _prepare_write_target(workspace, plugin_dest)
        else:
            plugin_dest.parent.mkdir(parents=True, exist_ok=True)
        plugin_dest.write_bytes(plugin_text.encode("utf-8"))
        written.append(plugin_dest)

    return written


def _update_agent_steps(workspace: Path, agent: str, max_steps: int) -> None:
    agent_path = workspace / ".opencode" / "agents" / f"{agent}.md"
    if not agent_path.is_file():
        return
    try:
        text = agent_path.read_text(encoding="utf-8")
        updated = _STEPS_FRONTMATTER_RE.sub(f"steps: {max(1, int(max_steps))}", text, count=1)
        if updated != text:
            agent_path.write_text(updated, encoding="utf-8")
    except OSError:
        logger.warning("Failed to update steps in %s", agent_path, exc_info=True)


def kill_process_tree(
    proc: subprocess.Popen[bytes],
    *,
    on_warning: Callable[[str], None] | None = None,
) -> None:
    """Terminate ``proc`` and all descendant processes on Windows and POSIX."""

    def _warn(message: str) -> None:
        if on_warning is not None:
            on_warning(message)
        else:
            logger.warning("%s", message)

    if sys.platform == "win32":
        if proc.poll() is not None:
            # `taskkill /T /PID` cannot walk descendants once the parent PID has exited.
            return
        try:
            res = subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
                capture_output=True,
                check=False,
                timeout=10.0,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            _warn(f"taskkill failed for pid {proc.pid}: {exc}; falling back to proc.kill()")
            with contextlib.suppress(OSError):
                proc.kill()
        else:
            if res.returncode != 0:
                output = (res.stderr or res.stdout or b"").decode("utf-8", errors="replace")
                detail = _tail_stderr(output)
                suffix = f": {detail}" if detail else ""
                _warn(
                    f"taskkill exited with code {res.returncode} for pid {proc.pid}{suffix}; "
                    "falling back to proc.kill()"
                )
                with contextlib.suppress(OSError):
                    proc.kill()
    else:
        pgid = proc.pid
        sent_sigterm = False
        try:
            os.killpg(pgid, signal.SIGTERM)
            sent_sigterm = True
        except ProcessLookupError:
            pass
        except (PermissionError, OSError):
            if proc.poll() is None:
                with contextlib.suppress(OSError):
                    proc.terminate()
        if proc.poll() is None:
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.wait(timeout=0.5)
        elif sent_sigterm:
            time.sleep(0.5)
        try:
            os.killpg(pgid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except (PermissionError, OSError):
            if proc.poll() is None:
                with contextlib.suppress(OSError):
                    proc.kill()
    with contextlib.suppress(subprocess.TimeoutExpired):
        proc.wait(timeout=5.0)


def _tail_stderr(stderr_text: str) -> str:
    lines = [line.rstrip() for line in stderr_text.splitlines() if line.strip()]
    if not lines:
        return ""
    tail = "\n".join(lines[-_MAX_ERROR_LINES:])
    if len(tail) <= _MAX_ERROR_CHARS:
        return tail
    return "..." + tail[-(_MAX_ERROR_CHARS - 3) :]


def _format_process_error(exit_code: int, stderr_text: str, stream_errors: Sequence[str]) -> str:
    parts: list[str] = []
    tail = _tail_stderr(stderr_text)
    if tail:
        parts.append(tail)
    if stream_errors:
        joined = "; ".join(stream_errors)
        if joined not in tail:
            parts.append(joined)
    if parts:
        return "\n".join(parts)
    return f"opencode exited with code {exit_code}"


def _normalize_stdout_line(raw_line: bytes) -> str:
    """Decode one stdout line and end it with a bare LF.

    opencode on Windows ends its lines with CRLF; written through a text-mode
    file, that became CR CR LF in ``trajectory.jsonl``. A last line without a
    newline (a process cut off mid-line) is terminated too, so a resumed turn
    starts on a new line instead of being glued to it.
    """
    decoded = raw_line.decode("utf-8", errors="replace")
    if decoded.endswith("\n"):
        decoded = decoded[:-1]
    return decoded.rstrip("\r") + "\n"


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
            fh.flush()
        tmp_path.replace(path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def _spawn_process(argv: Sequence[str], *, cwd: Path) -> subprocess.Popen[bytes]:
    if sys.platform == "win32":
        return subprocess.Popen(
            list(argv),
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
        )
    else:
        return subprocess.Popen(
            list(argv),
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )


def _normalize_executable(executable: str | Sequence[str]) -> tuple[str, ...]:
    if isinstance(executable, str):
        cleaned = executable.strip()
        if not cleaned:
            raise ValueError("executable must be a non-empty string")
        return (cleaned,)
    parts = [str(item) for item in executable]
    if not parts or not parts[0].strip():
        raise ValueError("executable sequence must be non-empty")
    return tuple(parts)


def _resolve_configured_executable(executable: str | Sequence[str] | None) -> tuple[str, ...]:
    if executable is not None:
        return _normalize_executable(executable)
    env_executable = os.environ.get(EXECUTABLE_ENV_VAR)
    if env_executable is not None and env_executable.strip():
        return _normalize_executable(env_executable)
    return (DEFAULT_EXECUTABLE,)


def _is_bare_executable_name(executable: str) -> bool:
    return "/" not in executable and "\\" not in executable and ":" not in executable


def _find_npm_native_exe(shim_path: Path, *, preferred_name: str | None = None) -> Path | None:
    bin_dir = shim_path.parent / "node_modules" / "@opencode" / "cli" / "bin"
    stems: list[str] = []
    for raw_stem in (preferred_name, shim_path.stem.lower(), shim_path.stem):
        if raw_stem and raw_stem not in stems:
            stems.append(raw_stem)
    for stem in stems:
        candidate = bin_dir / f"{stem}.exe"
        if candidate.is_file():
            return candidate
    return None


def resolve_executable(executable: str) -> str:
    """Resolve ``executable`` before launching, handling Windows npm shims.

    On POSIX, ``executable`` is returned unchanged. On Windows, a bare name (no
    path separator) is resolved with :func:`shutil.which`: ``.exe`` hits are
    returned directly, while ``.cmd``/``.bat``/``.ps1`` shims are mapped to the
    sibling native binary at ``<shim dir>/node_modules/@opencode/cli/bin/<name>.exe``.
    Shims are never launched directly; if no native ``.exe`` exists,
    :class:`ExecutableResolutionError` is raised.
    """
    # An if/else on sys.platform keeps both branches type-checked on each platform.
    if sys.platform == "win32":
        return _resolve_windows_executable(executable)
    else:
        return executable


def _find_file_on_path(name: str) -> str | None:
    for directory in os.environ.get("PATH", "").split(os.pathsep):
        if not directory:
            continue
        candidate = Path(directory) / name
        if candidate.is_file():
            return str(candidate)
    return None


def _resolve_windows_executable(executable: str) -> str:
    is_bare = _is_bare_executable_name(executable)
    if is_bare:
        found = shutil.which(executable)
        names_shim = Path(executable).suffix.lower() in _WINDOWS_SHIM_SUFFIXES
        if found is None and names_shim:
            # shutil.which skips extensions missing from PATHEXT; a named shim must
            # still be mapped, never handed to CreateProcess (cmd.exe re-parses argv).
            found = _find_file_on_path(executable)
            if found is None:
                raise ExecutableResolutionError(
                    f"Windows shim '{executable}' was not found on PATH; "
                    "pass --option executable=<path to opencode.exe> "
                    f"(or set {EXECUTABLE_ENV_VAR})"
                )
        if found is None:
            return executable
        resolved_path = Path(found)
    else:
        resolved_path = Path(executable)

    suffix = resolved_path.suffix.lower()
    if suffix == ".exe":
        return str(resolved_path) if is_bare else executable
    if suffix in _WINDOWS_SHIM_SUFFIXES:
        preferred = Path(executable).stem if is_bare else None
        native = _find_npm_native_exe(resolved_path, preferred_name=preferred)
        if native is not None:
            return str(native)
        expected_stem = preferred or resolved_path.stem
        expected = (
            resolved_path.parent
            / "node_modules"
            / "@opencode"
            / "cli"
            / "bin"
            / f"{expected_stem}.exe"
        )
        raise ExecutableResolutionError(
            f"found Windows shim '{resolved_path}' for '{executable}', "
            f"but native binary '{expected}' was not found; "
            "shims cannot be launched directly; pass "
            "--option executable=<path to opencode.exe> "
            f"(or set {EXECUTABLE_ENV_VAR})"
        )
    return str(resolved_path) if is_bare else executable


def _resolve_argv(argv: Sequence[str]) -> list[str]:
    items = list(argv)
    if not items:
        return items
    items[0] = resolve_executable(items[0])
    return items


def _parse_positive_float(value: object, *, name: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a positive number, got {value!r}")
    if isinstance(value, (int, float)):
        parsed = float(value)
    elif isinstance(value, str):
        try:
            parsed = float(value.strip())
        except ValueError as exc:
            raise ValueError(f"{name} must be a positive number, got {value!r}") from exc
    else:
        raise ValueError(f"{name} must be a positive number, got {value!r}")
    if parsed <= 0.0:
        raise ValueError(f"{name} must be > 0, got {parsed}")
    return parsed


class OpencodeBackend:
    """Backend driving ``opencode run --standalone --auto --format json``."""

    name: str = "opencode"

    def __init__(
        self,
        *,
        executable: str | Sequence[str] | None = None,
        model: str | None = None,
        agent: str = DEFAULT_AGENT,
        template_dir: Path | None = None,
        export_timeout_s: float = DEFAULT_EXPORT_TIMEOUT_S,
    ) -> None:
        self._executable = _resolve_configured_executable(executable)
        resolved_model = model if model is not None else os.environ.get("HARNESS_OPENCODE_MODEL")
        self._model = resolved_model.strip() if isinstance(resolved_model, str) else ""
        cleaned_agent = agent.strip()
        if not cleaned_agent:
            raise ValueError("agent must be a non-empty string")
        self._agent = cleaned_agent
        self._template_dir = template_dir
        self._export_timeout_s = _parse_positive_float(export_timeout_s, name="export_timeout_s")
        self._warnings: list[str] = []
        self._workspace_protected: dict[Path, tuple[str, ...]] = {}
        self._session_protected: dict[str, tuple[str, ...]] = {}
        self._session_reported_usage: dict[str, tuple[int, int, float]] = {}

    @property
    def executable(self) -> tuple[str, ...]:
        return self._executable

    @property
    def model(self) -> str:
        return self._model

    @property
    def agent(self) -> str:
        return self._agent

    @property
    def warnings(self) -> tuple[str, ...]:
        """Warnings recorded during runs (e.g., failed session export)."""
        return tuple(self._warnings)

    def _record_warning(
        self,
        out_dir: Path,
        message: str,
        *,
        warning_type: str | None = None,
        files: Sequence[str] | None = None,
    ) -> None:
        self._warnings.append(message)
        logger.warning("%s", message)
        payload: dict[str, Any] = {"warning": message}
        if warning_type is not None:
            payload["type"] = warning_type
        if files is not None:
            payload["files"] = list(files)
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
            with (out_dir / WARNINGS_FILENAME).open("a", encoding="utf-8", newline="\n") as fh:
                fh.write(json.dumps(payload) + "\n")
        except OSError:
            logger.warning("Failed to persist warning to %s", out_dir / WARNINGS_FILENAME)

    def _build_run_argv(self, message: str, *, session: str | None = None) -> list[str]:
        argv = [
            *self._executable,
            "run",
            "--standalone",
            "--auto",
            "--format",
            "json",
            "--agent",
            self._agent,
        ]
        if self._model:
            argv.extend(["--model", self._model])
        if session is not None:
            argv.extend(["--session", session])
        argv.append(message)
        return argv

    def _export_session(
        self,
        session_id: str,
        *,
        workspace: Path,
        out_dir: Path,
        timeout_s: float,
    ) -> SessionExportSummary | None:
        argv = [*self._executable, "session", "export", "--standalone", session_id]
        try:
            resolved_argv = _resolve_argv(argv)
            proc = _spawn_process(resolved_argv, cwd=workspace)
        except OSError as exc:
            self._record_warning(out_dir, f"session export failed to start: {exc}")
            return None

        stdout_bytes = b""
        stderr_bytes = b""
        try:
            stdout_bytes, stderr_bytes = proc.communicate(timeout=timeout_s)
        except subprocess.TimeoutExpired:
            kill_process_tree(proc, on_warning=lambda msg: self._record_warning(out_dir, msg))
            with contextlib.suppress(OSError):
                if proc.stdout is not None:
                    proc.stdout.close()
                if proc.stderr is not None:
                    proc.stderr.close()
            self._record_warning(
                out_dir,
                f"session export timed out after {timeout_s:.2f}s for {session_id}",
            )
            return None
        except OSError as exc:
            kill_process_tree(proc, on_warning=lambda msg: self._record_warning(out_dir, msg))
            self._record_warning(out_dir, f"session export IO error: {exc}")
            return None

        if proc.returncode != 0:
            err_detail = _tail_stderr(stderr_bytes.decode("utf-8", errors="replace"))
            suffix = f": {err_detail}" if err_detail else ""
            self._record_warning(
                out_dir,
                f"session export exited with code {proc.returncode}{suffix}",
            )
            return None

        text = stdout_bytes.decode("utf-8", errors="replace").strip()
        if not text:
            self._record_warning(out_dir, "session export returned empty output")
            return None
        try:
            summary = parse_session_export(text)
        except (json.JSONDecodeError, ValueError, OverflowError) as exc:
            self._record_warning(out_dir, f"session export returned invalid JSON: {exc}")
            return None

        try:
            _atomic_write_text(out_dir / SESSION_EXPORT_FILENAME, text + "\n")
        except OSError as exc:
            self._record_warning(out_dir, f"failed to write session export: {exc}")
        return summary

    def _resolve_turn_usage(
        self,
        parsed: ParsedStream,
        export_summary: SessionExportSummary | None,
        *,
        session_id: str,
        is_resume: bool,
        out_dir: Path,
    ) -> Usage:
        if (
            export_summary is not None
            and export_summary.tokens is not None
            and export_summary.has_input_output_tokens
            and export_summary.cost_usd is not None
        ):
            exp_in = export_summary.tokens.input
            exp_out = export_summary.tokens.output
            exp_cost = export_summary.cost_usd
            if is_resume and session_id in self._session_reported_usage:
                prev_in, prev_out, prev_cost = self._session_reported_usage[session_id]
                if exp_in >= prev_in and exp_out >= prev_out and exp_cost >= prev_cost - 1e-12:
                    turn_in = exp_in - prev_in
                    turn_out = exp_out - prev_out
                    turn_cost = max(0.0, exp_cost - prev_cost)
                else:
                    self._record_warning(
                        out_dir,
                        f"session export totals for {session_id} decreased "
                        f"(prev=({prev_in}, {prev_out}, {prev_cost:.6f}), "
                        f"new=({exp_in}, {exp_out}, {exp_cost:.6f})); "
                        "falling back to stream usage",
                    )
                    return Usage(
                        steps=parsed.usage.steps,
                        input_tokens=parsed.usage.input_tokens,
                        output_tokens=parsed.usage.output_tokens,
                        cost_usd=parsed.usage.cost_usd,
                        known=False,
                    )
            else:
                turn_in, turn_out, turn_cost = exp_in, exp_out, exp_cost

            if session_id:
                self._session_reported_usage[session_id] = (exp_in, exp_out, exp_cost)
            return Usage(
                steps=parsed.usage.steps,
                input_tokens=turn_in,
                output_tokens=turn_out,
                cost_usd=turn_cost,
                known=True,
            )

        if export_summary is not None:
            missing: list[str] = []
            if export_summary.tokens is None or not export_summary.has_input_output_tokens:
                missing.append("tokens")
            if export_summary.cost_usd is None:
                missing.append("cost")
            self._record_warning(
                out_dir,
                f"session export missing valid {' and '.join(missing)}; "
                "falling back to stream usage",
            )

        if session_id:
            if is_resume and session_id in self._session_reported_usage:
                prev_in, prev_out, prev_cost = self._session_reported_usage[session_id]
                self._session_reported_usage[session_id] = (
                    prev_in + parsed.usage.input_tokens,
                    prev_out + parsed.usage.output_tokens,
                    prev_cost + parsed.usage.cost_usd,
                )
            else:
                self._session_reported_usage[session_id] = (
                    parsed.usage.input_tokens,
                    parsed.usage.output_tokens,
                    parsed.usage.cost_usd,
                )
        return parsed.usage

    def _run_turn(
        self,
        *,
        argv: Sequence[str],
        workspace: Path,
        budget: Budget,
        out_dir: Path,
        append_trajectory: bool,
        fallback_session: str = "",
        expected_template_hashes: Mapping[str, str] | None = None,
    ) -> Turn:
        turn_start = time.monotonic()
        deadline = turn_start + budget.max_seconds
        out_dir.mkdir(parents=True, exist_ok=True)
        trajectory_path = out_dir / TRAJECTORY_FILENAME

        if budget.max_seconds <= 0.0:
            return Turn(
                session=fallback_session,
                stop_reason=StopReason.TIME_LIMIT,
                usage=Usage(known=False),
                trajectory_path=trajectory_path,
            )
        if budget.max_steps <= 0:
            return Turn(
                session=fallback_session,
                stop_reason=StopReason.STEP_LIMIT,
                usage=Usage(known=False),
                trajectory_path=trajectory_path,
            )

        mode = "a" if append_trajectory else "w"
        # Ensure trajectory file exists even if the process emits nothing.
        with trajectory_path.open(mode, encoding="utf-8", newline="\n"):
            pass

        try:
            resolved_argv = _resolve_argv(argv)
            proc = _spawn_process(resolved_argv, cwd=workspace)
        except OSError as exc:
            return Turn(
                session=fallback_session,
                stop_reason=StopReason.ERROR,
                usage=Usage(known=False),
                trajectory_path=trajectory_path,
                error=f"failed to start opencode: {exc}",
            )

        turn_lines: list[str] = []
        stderr_chunks = bytearray()
        io_warnings: list[str] = []

        def _drain_stdout() -> None:
            stream = proc.stdout
            if stream is None:
                return
            try:
                with trajectory_path.open("a", encoding="utf-8", newline="\n") as fh:
                    for raw_line in iter(stream.readline, b""):
                        decoded = _normalize_stdout_line(raw_line)
                        turn_lines.append(decoded)
                        try:
                            fh.write(decoded)
                            fh.flush()
                        except OSError as exc:
                            io_warnings.append(f"trajectory write failed: {exc}")
            except OSError as exc:
                io_warnings.append(f"stdout reader failed: {exc}")
            finally:
                with contextlib.suppress(OSError):
                    stream.close()

        def _drain_stderr() -> None:
            stream = proc.stderr
            if stream is None:
                return
            try:
                while True:
                    chunk = stream.read(4096)
                    if not chunk:
                        break
                    stderr_chunks.extend(chunk)
                    if len(stderr_chunks) > _MAX_STDERR_BYTES:
                        del stderr_chunks[: len(stderr_chunks) - _MAX_STDERR_BYTES]
            except OSError as exc:
                io_warnings.append(f"stderr reader failed: {exc}")
            finally:
                with contextlib.suppress(OSError):
                    stream.close()

        stdout_thread = threading.Thread(target=_drain_stdout, daemon=True)
        stderr_thread = threading.Thread(target=_drain_stderr, daemon=True)
        stdout_thread.start()
        stderr_thread.start()

        timed_out = False
        try:
            proc.wait(timeout=budget.max_seconds)
        except subprocess.TimeoutExpired:
            timed_out = True
            kill_process_tree(proc, on_warning=lambda msg: self._record_warning(out_dir, msg))
        except BaseException:
            kill_process_tree(proc, on_warning=lambda msg: self._record_warning(out_dir, msg))
            raise

        stdout_thread.join(timeout=5.0)
        stderr_thread.join(timeout=5.0)

        for warning in io_warnings:
            self._record_warning(out_dir, warning)

        parsed: ParsedStream = parse_event_stream(turn_lines)
        resolved_session = parsed.session_id or fallback_session
        stderr_text = stderr_chunks.decode("utf-8", errors="replace")
        exit_code = proc.returncode if proc.returncode is not None else -1
        has_turn_events = any(
            isinstance(ev, (StepStartEvent, ToolUseEvent, StepFinishEvent, TextEvent))
            for ev in parsed.events
        )

        if timed_out:
            stop_reason = StopReason.TIME_LIMIT
            error = ""
        elif exit_code != 0:
            stop_reason = StopReason.ERROR
            error = _format_process_error(exit_code, stderr_text, parsed.errors)
        elif parsed.step_limit_reached:
            stop_reason = StopReason.STEP_LIMIT
            error = ""
        elif parsed.errors and not parsed.ended_normally:
            stop_reason = StopReason.ERROR
            error = "; ".join(parsed.errors)
        elif not has_turn_events:
            stop_reason = StopReason.ERROR
            tail = _tail_stderr(stderr_text)
            error = (
                f"opencode produced no events\n{tail}" if tail else "opencode produced no events"
            )
        elif not parsed.ended_normally:
            stop_reason = StopReason.ERROR
            tail = _tail_stderr(stderr_text)
            error = (
                f"opencode turn did not finish\n{tail}" if tail else "opencode turn did not finish"
            )
        else:
            stop_reason = StopReason.DONE
            error = ""

        if expected_template_hashes:
            tampered = _find_tampered_template_files(workspace, expected_template_hashes)
            if tampered:
                tamper_msg = (
                    "template file(s) modified, deleted, or added during turn: "
                    + ", ".join(tampered)
                )
                self._record_warning(
                    out_dir,
                    tamper_msg,
                    warning_type="template_tampered",
                    files=tampered,
                )

        # Export session within the remaining turn budget without changing stop_reason.
        export_summary: SessionExportSummary | None = None
        if (
            not timed_out
            and exit_code == 0
            and stop_reason is not StopReason.ERROR
            and resolved_session
        ):
            remaining_s = deadline - time.monotonic()
            if remaining_s <= 0.0:
                self._record_warning(
                    out_dir,
                    f"skipped session export for {resolved_session}: no turn budget time remaining",
                )
            else:
                export_summary = self._export_session(
                    resolved_session,
                    workspace=workspace,
                    out_dir=out_dir,
                    timeout_s=min(self._export_timeout_s, remaining_s),
                )

        usage = self._resolve_turn_usage(
            parsed,
            export_summary,
            session_id=resolved_session,
            is_resume=append_trajectory,
            out_dir=out_dir,
        )

        return Turn(
            session=resolved_session,
            stop_reason=stop_reason,
            usage=usage,
            trajectory_path=trajectory_path,
            error=error,
        )

    def start(self, task: Task, workspace: Path, budget: Budget, out_dir: Path) -> Turn:
        """Render the opencode template into ``workspace`` and run the initial turn."""
        # Read only task.instruction and task.protected; never touch task.root or hidden_dir.
        instruction = task.instruction
        protected = tuple(task.protected)
        self._workspace_protected[workspace.resolve()] = protected

        try:
            written = render_opencode_template(
                workspace,
                protected=protected,
                max_steps=budget.max_steps,
                template_dir=self._template_dir,
                allow_existing=False,
            )
        except (TemplateCollisionError, FileNotFoundError, ValueError, OSError) as exc:
            return Turn(
                session="",
                stop_reason=StopReason.ERROR,
                usage=Usage(known=False),
                error=str(exc),
            )

        expected_hashes = _hash_template_files(workspace, written)
        argv = self._build_run_argv(instruction)
        turn = self._run_turn(
            argv=argv,
            workspace=workspace,
            budget=budget,
            out_dir=out_dir,
            append_trajectory=False,
            expected_template_hashes=expected_hashes,
        )
        if turn.session:
            self._session_protected[turn.session] = protected
        return turn

    def resume(
        self,
        session: str,
        feedback: str,
        workspace: Path,
        budget: Budget,
        out_dir: Path,
    ) -> Turn:
        """Resume an existing opencode session with gate failure ``feedback``."""
        if not session.strip():
            return Turn(
                session=session,
                stop_reason=StopReason.ERROR,
                usage=Usage(known=False),
                error="missing opencode session id for resume",
            )

        protected = self._session_protected.get(
            session, self._workspace_protected.get(workspace.resolve(), ())
        )
        try:
            written = render_opencode_template(
                workspace,
                protected=protected,
                max_steps=budget.max_steps,
                template_dir=self._template_dir,
                allow_existing=True,
            )
        except (FileNotFoundError, ValueError, OSError) as exc:
            return Turn(
                session=session,
                stop_reason=StopReason.ERROR,
                usage=Usage(known=False),
                error=str(exc),
            )

        if self._agent != DEFAULT_AGENT:
            _update_agent_steps(workspace, self._agent, budget.max_steps)
        expected_hashes = _hash_template_files(workspace, written)
        argv = self._build_run_argv(feedback, session=session)
        return self._run_turn(
            argv=argv,
            workspace=workspace,
            budget=budget,
            out_dir=out_dir,
            append_trajectory=True,
            fallback_session=session,
            expected_template_hashes=expected_hashes,
        )


def create(
    executable: str | Sequence[str] | None = None,
    model: str | None = None,
    agent: str = DEFAULT_AGENT,
    **options: Any,
) -> OpencodeBackend:
    """Create an :class:`OpencodeBackend` for ``load_backend('opencode', ...)``."""
    remaining = dict(options)
    raw_template_dir = remaining.pop("template_dir", None)
    raw_export_timeout = remaining.pop("export_timeout_s", DEFAULT_EXPORT_TIMEOUT_S)

    if remaining:
        unknown = ", ".join(sorted(remaining))
        raise ValueError(f"Unknown option(s) for opencode backend: {unknown}")

    template_dir: Path | None = None
    if raw_template_dir is not None:
        if isinstance(raw_template_dir, Path):
            template_dir = raw_template_dir
        elif isinstance(raw_template_dir, str) and raw_template_dir.strip():
            template_dir = Path(raw_template_dir)
        else:
            raise ValueError(
                f"template_dir must be a Path or non-empty string, got {raw_template_dir!r}"
            )

    if model is not None and not isinstance(model, str):
        raise ValueError(f"model must be a string or None, got {type(model).__name__}")
    if not isinstance(agent, str):
        raise ValueError(f"agent must be a string, got {type(agent).__name__}")

    export_timeout_s = _parse_positive_float(raw_export_timeout, name="export_timeout_s")
    return OpencodeBackend(
        executable=executable,
        model=model,
        agent=agent,
        template_dir=template_dir,
        export_timeout_s=export_timeout_s,
    )
