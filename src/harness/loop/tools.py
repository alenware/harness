"""Workspace-confined tools for the native agent loop.

Every tool returns a string message for the model and never raises for bad
model input (invalid JSON, missing keys, bad paths, protected files, or failed
commands). Infrastructure failures from the command ``Runner`` propagate so the
caller can report ``StopReason.ERROR``.
"""

from __future__ import annotations

import json
import math
import re
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

from harness.contracts import Runner
from harness.runners.docker import SandboxError
from harness.workspace import HARNESS_DIR_NAME

MAX_VIEW_LINES = 400
MAX_TOOL_OUTPUT_CHARS = 8_000
MAX_BASH_TIMEOUT_S = 120.0
DEFAULT_BASH_TIMEOUT_S = 60.0

VALID_TOOL_NAMES: tuple[str, ...] = ("view", "str_replace", "write_file", "bash")

TOOL_DEFINITIONS: tuple[dict[str, Any], ...] = (
    {
        "type": "function",
        "function": {
            "name": "view",
            "description": (
                "Read a UTF-8 text file with 1-based line numbers (at most 400 lines per call), "
                "or list the entries of a directory. Paths are relative to the workspace root."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Relative path to a file or directory (use '.' for root).",
                    },
                    "start": {
                        "type": "integer",
                        "description": "Optional 1-based inclusive starting line number for files.",
                    },
                    "end": {
                        "type": "integer",
                        "description": "Optional 1-based inclusive ending line number for files.",
                    },
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "str_replace",
            "description": (
                "Replace an exact substring in an existing file. `old` must occur exactly once."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Relative path to the file to edit.",
                    },
                    "old": {
                        "type": "string",
                        "description": "Exact non-empty text to find (must match once).",
                    },
                    "new": {
                        "type": "string",
                        "description": "Replacement text.",
                    },
                },
                "required": ["path", "old", "new"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Create or overwrite a UTF-8 file, creating parent directories.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {
                        "type": "string",
                        "description": "Relative path to the file to create or overwrite.",
                    },
                    "content": {
                        "type": "string",
                        "description": "Full text content to write.",
                    },
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "bash",
            "description": (
                "Run a bash command in the workspace via the sandboxed Runner. "
                "Returns the exit code and combined output."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {
                        "type": "string",
                        "description": "Shell command passed to `bash -lc`.",
                    },
                    "timeout_s": {
                        "type": "number",
                        "description": "Optional timeout in seconds (capped at 120).",
                    },
                },
                "required": ["command"],
            },
        },
    },
)


class PathConfinementError(ValueError):
    """Raised internally when a requested path is outside the allowed workspace."""


class _RunnerInfraError(Exception):
    """Internal carrier so runner infrastructure failures propagate out of execute()."""

    def __init__(self, cause: Exception) -> None:
        super().__init__(str(cause))
        self.cause = cause


def _is_valid_utf8_str(text: str) -> bool:
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def truncate_output(text: str, max_chars: int = MAX_TOOL_OUTPUT_CHARS) -> str:
    """Cap ``text`` at ``max_chars`` characters, keeping head and tail with a cut line."""
    if max_chars <= 0:
        return ""
    if len(text) <= max_chars:
        return text
    template = "\n... [truncated {removed} characters] ...\n"
    max_marker_len = len(template.format(removed=len(text)))
    if max_chars <= max_marker_len:
        return text[:max_chars]
    keep = max_chars - max_marker_len
    head_len = keep // 2
    tail_len = keep - head_len
    removed = len(text) - head_len - tail_len
    marker = template.format(removed=removed)
    tail = text[-tail_len:] if tail_len else ""
    return f"{text[:head_len]}{marker}{tail}"


def _glob_to_regex(pattern: str) -> re.Pattern[str]:
    norm = pattern.replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    norm = norm.rstrip("/")
    i = 0
    n = len(norm)
    parts: list[str] = ["^"]
    while i < n:
        if norm[i : i + 2] == "**":
            if i + 2 < n and norm[i + 2] == "/":
                parts.append("(?:.*/)?")
                i += 3
            else:
                parts.append(".*")
                i += 2
        elif norm[i] == "*":
            parts.append("[^/]*")
            i += 1
        elif norm[i] == "?":
            parts.append("[^/]")
            i += 1
        elif norm[i] == "[":
            j = i + 1
            if j < n and norm[j] in ("!", "^"):
                j += 1
            if j < n and norm[j] == "]":
                j += 1
            while j < n and norm[j] != "]":
                j += 1
            if j >= n:
                parts.append(re.escape("["))
                i += 1
            else:
                char_class = norm[i + 1 : j]
                if char_class.startswith("!"):
                    char_class = "^" + char_class[1:]
                parts.append(f"[{char_class}]")
                i = j + 1
        else:
            parts.append(re.escape(norm[i]))
            i += 1
    parts.append("$")
    flags = re.IGNORECASE if sys.platform == "win32" else 0
    return re.compile("".join(parts), flags)


def _matches_protected_rule(rel_posix: str, rule: str) -> bool:
    norm_rule = rule.replace("\\", "/")
    while norm_rule.startswith("./"):
        norm_rule = norm_rule[2:]
    if not norm_rule:
        return False
    if _glob_to_regex(norm_rule).match(rel_posix) is not None:
        return True
    # Protect the root directory name itself for rules like `tests/**`.
    if norm_rule.endswith("/**"):
        prefix = norm_rule[:-3].rstrip("/")
        if prefix:
            return _glob_to_regex(prefix).match(rel_posix) is not None
    return False


def find_protected_rule(rel_paths: Sequence[str], protected: Sequence[str]) -> str | None:
    """Return the first ``protected`` rule matching any path in ``rel_paths``, or ``None``."""
    for rule in protected:
        for rel in rel_paths:
            if rel and _matches_protected_rule(rel, rule):
                return rule
    return None


def resolve_workspace_path(
    workspace: Path,
    raw_path: str,
    *,
    allow_root: bool = False,
) -> tuple[Path, str, str]:
    """Validate ``raw_path`` in ``workspace``; return ``(resolved, lexical_rel, resolved_rel)``.

    Rejects absolute paths, drive-qualified paths, NUL bytes, ``..`` escapes,
    symlinks escaping the workspace, and any path referencing ``.harness/``.
    """
    if "\x00" in raw_path:
        raise PathConfinementError("path must not contain NUL bytes; pass a valid relative path")
    if not _is_valid_utf8_str(raw_path):
        raise PathConfinementError("path must be valid UTF-8 without lone surrogates")

    if (
        raw_path.startswith(("/", "\\"))
        or Path(raw_path).is_absolute()
        or PurePosixPath(raw_path).is_absolute()
        or PureWindowsPath(raw_path).is_absolute()
        or PureWindowsPath(raw_path).drive != ""
    ):
        raise PathConfinementError(
            f"absolute or drive-qualified path {raw_path!r} is not allowed; "
            "use a path relative to the workspace root"
        )

    normalized = raw_path.replace("\\", "/")
    raw_segments = [seg for seg in normalized.split("/") if seg not in ("", ".")]

    if sys.platform == "win32" and any(":" in seg for seg in raw_segments):
        raise PathConfinementError(
            f"path {raw_path!r} contains ':' which is not allowed; use a plain relative path"
        )

    if any(seg.lower() == HARNESS_DIR_NAME for seg in raw_segments):
        raise PathConfinementError(
            f"access to '{HARNESS_DIR_NAME}/' is forbidden; choose a workspace source path"
        )

    lexical_parts: list[str] = []
    for seg in raw_segments:
        if seg == "..":
            if not lexical_parts:
                raise PathConfinementError(
                    f"path {raw_path!r} escapes the workspace; stay inside the workspace root"
                )
            lexical_parts.pop()
        else:
            lexical_parts.append(seg)

    if not lexical_parts and not allow_root:
        raise PathConfinementError(
            f"path {raw_path!r} refers to the workspace root directory; specify a file path"
        )

    ws_root = workspace.resolve()

    # Walk each raw prefix before resolving the full target so an intermediate
    # symlink cannot hop outside the workspace and bounce back in via `..`.
    cursor = ws_root
    for seg in raw_segments:
        cursor = cursor / seg
        try:
            step_resolved = cursor.resolve(strict=False)
        except OSError as exc:
            raise PathConfinementError(f"cannot resolve path {raw_path!r}: {exc}") from exc
        if not step_resolved.is_relative_to(ws_root):
            raise PathConfinementError(
                f"path {raw_path!r} resolves outside the workspace; stay inside the workspace"
            )

    candidate = ws_root.joinpath(*raw_segments) if raw_segments else ws_root
    try:
        resolved = candidate.resolve(strict=False)
    except OSError as exc:
        raise PathConfinementError(f"cannot resolve path {raw_path!r}: {exc}") from exc

    if not resolved.is_relative_to(ws_root):
        raise PathConfinementError(
            f"path {raw_path!r} resolves outside the workspace; stay inside the workspace"
        )

    resolved_rel_path = resolved.relative_to(ws_root)
    if any(part.lower() == HARNESS_DIR_NAME for part in resolved_rel_path.parts):
        raise PathConfinementError(
            f"access to '{HARNESS_DIR_NAME}/' is forbidden; choose a workspace source path"
        )

    lexical_rel = "/".join(lexical_parts)
    resolved_rel = "" if resolved_rel_path == Path() else resolved_rel_path.as_posix()

    if not resolved_rel and not allow_root:
        raise PathConfinementError(
            f"path {raw_path!r} refers to the workspace root directory; specify a file path"
        )

    return resolved, lexical_rel, resolved_rel


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _parse_arguments(raw_arguments: str) -> tuple[dict[str, Any] | None, str | None]:
    try:
        parsed = json.loads(raw_arguments)
    except json.JSONDecodeError as exc:
        return None, (
            f"Error: invalid JSON in tool arguments ({exc.msg} at position {exc.pos}). "
            "Pass a valid JSON object matching the tool schema."
        )
    except (ValueError, RecursionError) as exc:
        return None, (
            f"Error: invalid JSON in tool arguments ({exc}). "
            "Pass a valid JSON object matching the tool schema."
        )
    if not isinstance(parsed, dict):
        return None, (
            "Error: tool arguments must be a JSON object, "
            f"got {type(parsed).__name__}. Pass a JSON object with named parameters."
        )
    return parsed, None


class ToolExecutor:
    """Executes the four native loop tools confined to a single workspace."""

    def __init__(
        self,
        workspace: Path,
        *,
        protected: Sequence[str] = (),
        runner: Runner | None = None,
        max_output_chars: int = MAX_TOOL_OUTPUT_CHARS,
    ) -> None:
        self._workspace = workspace.resolve()
        self._protected = tuple(protected)
        self._runner = runner
        self._max_output_chars = max_output_chars

    @property
    def workspace(self) -> Path:
        return self._workspace

    @property
    def protected(self) -> tuple[str, ...]:
        return self._protected

    def execute(self, name: str, raw_arguments: str) -> str:
        """Parse ``raw_arguments`` as JSON, run tool ``name``, and return capped text."""
        if name not in VALID_TOOL_NAMES:
            allowed = ", ".join(VALID_TOOL_NAMES)
            return truncate_output(
                f"Error: unknown tool {name!r}. Available tools: {allowed}.",
                self._max_output_chars,
            )

        args, parse_err = _parse_arguments(raw_arguments)
        if parse_err is not None or args is None:
            return truncate_output(parse_err or "Error: invalid arguments.", self._max_output_chars)

        try:
            if name == "view":
                result = self._run_view(args)
            elif name == "str_replace":
                result = self._run_str_replace(args)
            elif name == "write_file":
                result = self._run_write_file(args)
            else:
                result = self._run_bash(args)
        except _RunnerInfraError as carrier:
            raise carrier.cause from None
        except SandboxError:
            raise
        except Exception as exc:
            result = (
                f"Error: tool {name!r} failed ({type(exc).__name__}: {exc}). "
                "Check the tool arguments and try again."
            )

        return truncate_output(result, self._max_output_chars)

    def _run_view(self, args: Mapping[str, Any]) -> str:
        raw_path = args.get("path")
        if not isinstance(raw_path, str):
            return "Error: missing or invalid required argument 'path' (must be a string)."

        start = args.get("start")
        end = args.get("end")
        if start is not None and not _is_int(start):
            return "Error: argument 'start' must be a positive integer."
        if end is not None and not _is_int(end):
            return "Error: argument 'end' must be a positive integer."
        if isinstance(start, int) and start < 1:
            return f"Error: argument 'start' must be >= 1, got {start}."
        if isinstance(end, int) and end < 1:
            return f"Error: argument 'end' must be >= 1, got {end}."
        if isinstance(start, int) and isinstance(end, int) and end < start:
            return f"Error: argument 'end' ({end}) must be >= 'start' ({start})."

        try:
            resolved, _lex_rel, _res_rel = resolve_workspace_path(
                self._workspace, raw_path, allow_root=True
            )
        except PathConfinementError as exc:
            return f"Error: {exc}"

        if not resolved.exists():
            return (
                f"Error: path {raw_path!r} does not exist. "
                "Use `view` on '.' or a parent directory to list available files."
            )

        if resolved.is_dir():
            return self._view_directory(resolved, raw_path)

        return self._view_file(resolved, raw_path, start=start, end=end)

    def _view_directory(self, directory: Path, raw_path: str) -> str:
        try:
            children = sorted(directory.iterdir(), key=lambda p: (not p.is_dir(), p.name))
        except OSError as exc:
            return f"Error: could not list directory {raw_path!r}: {exc}"

        entries: list[str] = []
        for child in children:
            if child.name.lower() == HARNESS_DIR_NAME:
                continue
            # Do not list symlinks whose resolved target escapes the workspace.
            try:
                child_resolved = child.resolve(strict=False)
            except OSError:
                continue
            if not child_resolved.is_relative_to(self._workspace):
                continue
            suffix = "/" if child.is_dir() else ""
            entries.append(f"{child.name}{suffix}")

        if not entries:
            return f"Directory {raw_path!r} is empty."
        return "\n".join(entries)

    def _view_file(
        self,
        file_path: Path,
        raw_path: str,
        *,
        start: int | None,
        end: int | None,
    ) -> str:
        try:
            raw_bytes = file_path.read_bytes()
        except OSError as exc:
            return f"Error: could not read file {raw_path!r}: {exc}"

        if b"\x00" in raw_bytes:
            return f"Error: file {raw_path!r} appears to be binary and cannot be viewed as text."

        try:
            text = raw_bytes.decode("utf-8")
        except UnicodeDecodeError:
            return f"Error: file {raw_path!r} is not valid UTF-8 text."

        lines = text.splitlines()
        total = len(lines)
        if total == 0:
            return f"{raw_path}: (empty file)"

        start_line = start if start is not None else 1
        if start_line > total:
            return (
                f"Error: start line {start_line} is past the end of {raw_path!r} "
                f"(file has {total} lines). Call `view` with start <= {total}."
            )

        requested_end = min(end, total) if end is not None else total
        max_end = min(requested_end, start_line + MAX_VIEW_LINES - 1)
        clipped = max_end < requested_end or (end is None and max_end < total)

        width = len(str(max_end))
        formatted = [
            f"{lineno:>{width}}: {lines[lineno - 1]}" for lineno in range(start_line, max_end + 1)
        ]
        if clipped:
            next_start = max_end + 1
            formatted.append(
                f"... [showing lines {start_line}-{max_end} of {total}; "
                f"call view with start={next_start} to see more]"
            )
        return "\n".join(formatted)

    def _run_str_replace(self, args: Mapping[str, Any]) -> str:
        raw_path = args.get("path")
        old = args.get("old")
        new = args.get("new")

        if not isinstance(raw_path, str):
            return "Error: missing or invalid required argument 'path' (must be a string)."
        if not isinstance(old, str):
            return "Error: missing or invalid required argument 'old' (must be a string)."
        if not isinstance(new, str):
            return "Error: missing or invalid required argument 'new' (must be a string)."
        if old == "":
            return "Error: argument 'old' must be non-empty. Provide the exact text to replace."
        if not _is_valid_utf8_str(old) or not _is_valid_utf8_str(new):
            return (
                "Error: arguments 'old' and 'new' must be valid UTF-8 strings without "
                "lone surrogates."
            )

        try:
            resolved, lex_rel, res_rel = resolve_workspace_path(
                self._workspace, raw_path, allow_root=False
            )
        except PathConfinementError as exc:
            return f"Error: {exc}"

        matched_rule = find_protected_rule((lex_rel, res_rel), self._protected)
        if matched_rule is not None:
            return (
                f"Error: write to {raw_path!r} refused because it matches protected rule "
                f"{matched_rule!r}. Edit only non-protected source files."
            )

        if not resolved.exists():
            return (
                f"Error: file {raw_path!r} does not exist. "
                "Use `view` to check paths or `write_file` to create a new file."
            )
        if resolved.is_dir():
            return f"Error: path {raw_path!r} is a directory, not a file."

        try:
            content = resolved.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            return f"Error: could not read {raw_path!r}: {exc}"

        count = content.count(old)
        if count == 0:
            return (
                f"Error: `old` text matched 0 times in {raw_path!r}; no changes were made. "
                "Use `view` to inspect the exact file contents and retry."
            )
        if count > 1:
            return (
                f"Error: `old` text matched {count} times in {raw_path!r}; expected exactly 1 "
                "match, so no changes were made. Include more surrounding context in `old`."
            )

        updated = content.replace(old, new, 1)
        try:
            resolved.write_text(updated, encoding="utf-8", newline="\n")
        except (OSError, UnicodeEncodeError) as exc:
            return f"Error: could not write {raw_path!r}: {exc}"

        return f"Replaced 1 occurrence in {res_rel}."

    def _run_write_file(self, args: Mapping[str, Any]) -> str:
        raw_path = args.get("path")
        content = args.get("content")

        if not isinstance(raw_path, str):
            return "Error: missing or invalid required argument 'path' (must be a string)."
        if not isinstance(content, str):
            return "Error: missing or invalid required argument 'content' (must be a string)."
        if not _is_valid_utf8_str(content):
            return (
                "Error: argument 'content' is not valid UTF-8 (contains lone surrogate "
                "code points); remove invalid characters and retry."
            )

        try:
            resolved, lex_rel, res_rel = resolve_workspace_path(
                self._workspace, raw_path, allow_root=False
            )
        except PathConfinementError as exc:
            return f"Error: {exc}"

        matched_rule = find_protected_rule((lex_rel, res_rel), self._protected)
        if matched_rule is not None:
            return (
                f"Error: write to {raw_path!r} refused because it matches protected rule "
                f"{matched_rule!r}. Edit only non-protected source files."
            )

        if resolved.exists() and resolved.is_dir():
            return f"Error: cannot overwrite directory {raw_path!r} with a file."

        try:
            resolved.parent.mkdir(parents=True, exist_ok=True)
            resolved.write_text(content, encoding="utf-8", newline="\n")
        except (OSError, UnicodeEncodeError) as exc:
            return f"Error: could not write {raw_path!r}: {exc}"

        return f"Wrote {len(content)} characters to {res_rel}."

    def _run_bash(self, args: Mapping[str, Any]) -> str:
        command = args.get("command")
        if not isinstance(command, str) or not command.strip():
            return "Error: missing or invalid required argument 'command' (non-empty string)."
        if "\x00" in command or not _is_valid_utf8_str(command):
            return (
                "Error: argument 'command' must be valid UTF-8 without NUL bytes or "
                "lone surrogates."
            )

        raw_timeout = args.get("timeout_s")
        timeout_s = DEFAULT_BASH_TIMEOUT_S
        if raw_timeout is not None:
            if not _is_number(raw_timeout):
                return "Error: argument 'timeout_s' must be a positive number."
            timeout_val = float(raw_timeout)
            if not math.isfinite(timeout_val) or timeout_val <= 0:
                return (
                    f"Error: argument 'timeout_s' must be a finite number > 0, got {raw_timeout}."
                )
            timeout_s = min(timeout_val, MAX_BASH_TIMEOUT_S)

        if self._runner is None:
            return "Error: no command runner is configured for `bash`."

        try:
            result = self._runner.run(["bash", "-lc", command], cwd=".", timeout_s=timeout_s)
        except Exception as exc:
            raise _RunnerInfraError(exc) from exc
        parts: list[str] = [f"exit_code: {result.exit_code}"]
        if result.timed_out:
            parts.append(f"timed_out: true (limit {timeout_s:g}s)")
        if result.stdout:
            parts.append(f"stdout:\n{result.stdout.rstrip()}")
        if result.stderr:
            parts.append(f"stderr:\n{result.stderr.rstrip()}")
        return "\n".join(parts)
