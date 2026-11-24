"""Gate running hidden Atheris/libFuzzer targets with fixed budget and seed."""

from __future__ import annotations

import contextlib
import math
import os
import re
import shutil
import stat
import subprocess
from collections.abc import Callable, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from pathlib import Path

from harness.contracts import GateContext, GateResult, Status
from harness.gates.properties import FIX_GUIDANCE, HIDDEN_PROPERTIES_NAME, HIDDEN_PROPERTIES_REL
from harness.runners.docker import CONTAINER_UID, DockerRunner, SandboxError
from harness.runners.local import LocalRunner
from harness.workspace import HARNESS_DIR_NAME, hidden_copy

HIDDEN_FUZZ_NAME = "hidden_fuzz"
HIDDEN_FUZZ_REL = f"{HARNESS_DIR_NAME}/{HIDDEN_FUZZ_NAME}"
ARTIFACTS_NAME = "fuzz-artifacts"
ARTIFACTS_REL = f"{HARNESS_DIR_NAME}/{ARTIFACTS_NAME}"
MIN_DIR_NAME = "fuzz-min"
MIN_ARTIFACT_REL = f"{HARNESS_DIR_NAME}/{MIN_DIR_NAME}/minimized"

MAX_COUNTEREXAMPLE_BYTES = 512
MAX_FEEDBACK_CHARS = 2_000
PER_INPUT_TIMEOUT_S = 5
RSS_LIMIT_MB = 768
RUNNER_TIMEOUT_GRACE_S = 30.0
MINIMIZE_CAP_S = 10.0

_ARTIFACT_PREFIXES = ("crash-", "timeout-", "oom-")

_STAT_RUNS_RE = re.compile(r"^stat::number_of_executed_units:\s*(\d+)\s*$", re.MULTILINE)
_DONE_RUNS_RE = re.compile(r"^Done\s+(\d+)\s+runs\s+in\b", re.MULTILINE)
_STEP_RUNS_RE = re.compile(r"^#(\d+)\s+", re.MULTILINE)
_SUMMARY_RE = re.compile(r"^SUMMARY:\s*(.+?)\s*$", re.MULTILINE)
_ARTIFACT_WRITTEN_RE = re.compile(r"Test unit written to\s+(\S+)")
_FILE_FRAME_RE = re.compile(r'^\s*File "([^"]+)", line \d+')
_EXC_LINE_RE = re.compile(
    r"^([A-Z][A-Za-z0-9_.]*(?:Error|Exception|Warning|Exit|Interrupt|StopIteration))(?::.*)?$"
)
_NO_MODULE_RE = re.compile(r"No module named '([^']+)'")
_CANNOT_IMPORT_RE = re.compile(r"cannot import name '[^']+' from '([^']+)'")
_LIBFUZZER_NOISE_PREFIXES = (
    "INFO:",
    "WARNING:",
    "SUMMARY:",
    "MS:",
    "Base64:",
    "artifact_prefix=",
    "stat::",
    "==",
    "===",
    "ALARM:",
)


@dataclass(frozen=True, slots=True)
class ParsedFuzzOutput:
    """Structured information extracted from Atheris/libFuzzer stdout and stderr."""

    runs: int | None
    exception_line: str | None
    summary_line: str | None
    artifact_path: str | None
    traceback_files: tuple[str, ...]
    missing_module: str | None


def _combine_output(stdout: str, stderr: str) -> str:
    if stdout and stderr:
        return f"{stdout}\n--- stderr ---\n{stderr}"
    return stdout or stderr


def _cap_chars(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 3] + "..."


def _handle_remove_readonly(
    func: Callable[[str], object],
    path: str,
    exc: BaseException,
) -> None:
    if isinstance(exc, PermissionError):
        Path(path).chmod(stat.S_IWRITE | stat.S_IREAD)
        func(path)
        return
    raise exc


def _remove_dir_quiet(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path, onexc=_handle_remove_readonly)


def _grant_container_write_acl(directory: Path) -> None:
    """Grant container uid 1000 write access to a temporary artifact dir on POSIX hosts.

    DockerRunner grants POSIX ACLs on the workspace root and ``cwd``, not on
    host-created subdirectories such as ``.harness/fuzz-artifacts``. On Linux
    hosts with ``euid != 1000`` (e.g. ``ubuntu-latest`` uid 1001), libFuzzer
    needs write access inside the artifact directory to write ``crash-*`` /
    ``timeout-*`` / ``oom-*`` files. Raises ``SandboxError`` if ``setfacl`` is
    missing or fails on a host that requires it.
    """
    geteuid = getattr(os, "geteuid", None)
    if not callable(geteuid):
        return
    host_uid = int(geteuid())
    if host_uid == CONTAINER_UID:
        return
    setfacl = shutil.which("setfacl")
    if setfacl is None:
        raise SandboxError(
            f"Cannot give the container user (uid {CONTAINER_UID}) write access to "
            f"{directory}. On a POSIX host whose uid is not {CONTAINER_UID}, the Docker "
            "runner needs POSIX ACLs: install the `acl` package (setfacl) on a "
            "filesystem that supports them."
        )
    try:
        proc = subprocess.run(
            [
                setfacl,
                "-m",
                f"u:{CONTAINER_UID}:rwx,d:u:{CONTAINER_UID}:rwx,d:u:{host_uid}:rwx",
                str(directory),
            ],
            capture_output=True,
            text=True,
            timeout=5.0,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise SandboxError(
            f"Failed to grant container user (uid {CONTAINER_UID}) write access to "
            f"{directory} via setfacl: {exc}"
        ) from exc
    if proc.returncode != 0:
        detail = proc.stderr.strip() or proc.stdout.strip() or f"exit code {proc.returncode}"
        raise SandboxError(
            f"Failed to grant container user (uid {CONTAINER_UID}) write access to "
            f"{directory} via setfacl: {detail}"
        )


def _extract_runs(text: str) -> int | None:
    for pattern in (_STAT_RUNS_RE, _DONE_RUNS_RE, _STEP_RUNS_RE):
        matches = pattern.findall(text)
        if matches:
            return int(matches[-1])
    return None


def _extract_traceback_info(text: str) -> tuple[tuple[str, ...], str | None]:
    """Return ``(frame_files, last_exception_line)`` from tracebacks in ``text``."""
    marker = "Traceback (most recent call last):"
    first_idx = text.find(marker)
    if first_idx != -1:
        all_files: list[str] = []
        for chunk in text[first_idx:].split(marker)[1:]:
            for line in chunk.splitlines():
                frame_match = _FILE_FRAME_RE.match(line)
                if frame_match is not None:
                    all_files.append(frame_match.group(1))
                    continue
                if not line.strip() or line.startswith((" ", "\t")):
                    continue
                if line.startswith(_LIBFUZZER_NOISE_PREFIXES):
                    break
                break
        last_idx = text.rfind(marker)
        exc_line: str | None = None
        for line in text[last_idx + len(marker) :].splitlines():
            if _FILE_FRAME_RE.match(line) is not None:
                continue
            if not line.strip() or line.startswith((" ", "\t")):
                continue
            if line.startswith(_LIBFUZZER_NOISE_PREFIXES):
                break
            exc_line = line.strip()
            break
        return tuple(all_files), exc_line

    # SyntaxError / IndentationError without a "Traceback" header.
    lines = text.splitlines()
    files: list[str] = []
    exc_line = None
    for idx, line in enumerate(lines):
        frame_match = _FILE_FRAME_RE.match(line)
        if frame_match is not None:
            files = [frame_match.group(1)]
            for follow in lines[idx + 1 :]:
                if not follow.strip() or follow.startswith((" ", "\t")):
                    continue
                if follow.startswith(_LIBFUZZER_NOISE_PREFIXES):
                    break
                if _EXC_LINE_RE.match(follow.strip()):
                    exc_line = follow.strip()
                break
    return tuple(files), exc_line


def _extract_missing_module(exc_line: str | None) -> str | None:
    if not exc_line:
        return None
    for pattern in (_NO_MODULE_RE, _CANNOT_IMPORT_RE):
        match = pattern.search(exc_line)
        if match is not None:
            return match.group(1)
    return None


def parse_fuzz_output(stdout: str, stderr: str) -> ParsedFuzzOutput:
    """Parse Atheris/libFuzzer stdout and stderr into stats, exception, and traceback metadata."""
    # LibFuzzer writes stats, SUMMARY, and artifact paths to stderr; reading stderr
    # only prevents submission stdout from spoofing parser output.
    runs = _extract_runs(stderr)

    summary_matches = _SUMMARY_RE.findall(stderr)
    summary_line = summary_matches[-1].strip() if summary_matches else None

    artifact_matches = _ARTIFACT_WRITTEN_RE.findall(stderr)
    artifact_path = artifact_matches[-1] if artifact_matches else None

    files, exc_line = _extract_traceback_info(stdout)
    if exc_line is None and not files:
        files, exc_line = _extract_traceback_info(stderr)
    elif exc_line is None:
        err_files, err_exc = _extract_traceback_info(stderr)
        if err_exc is not None:
            files, exc_line = err_files, err_exc

    return ParsedFuzzOutput(
        runs=runs,
        exception_line=exc_line,
        summary_line=summary_line,
        artifact_path=artifact_path,
        traceback_files=files,
        missing_module=_extract_missing_module(exc_line),
    )


def format_bytes_counterexample(
    data: bytes,
    *,
    max_bytes: int = MAX_COUNTEREXAMPLE_BYTES,
) -> str:
    """Format crashing bytes as a Python bytes literal, capped at ``max_bytes``, plus UTF-8."""
    total = len(data)
    if total > max_bytes:
        shown = data[:max_bytes]
        literal = f"{shown!r} (truncated to {max_bytes} of {total} bytes)"
    else:
        literal = f"{data!r} ({total} bytes)"

    try:
        decoded = data.decode("utf-8")
    except UnicodeDecodeError:
        return literal

    if total > max_bytes:
        decoded_shown = data[:max_bytes].decode("utf-8", errors="ignore")
        return f"{literal}\nutf-8: {decoded_shown!r}"
    return f"{literal}\nutf-8: {decoded!r}"


def _path_in_source_paths(file_path: str, source_paths: Sequence[str]) -> bool:
    norm = file_path.replace("\\", "/")
    if norm.startswith("<") and norm.endswith(">"):
        return False
    if f"/{HARNESS_DIR_NAME}/" in norm or norm.startswith(f"{HARNESS_DIR_NAME}/"):
        return False
    if "site-packages/" in norm:
        return False
    for raw_sp in source_paths:
        sp = raw_sp.replace("\\", "/").strip("/")
        if sp in ("", "."):
            if norm.startswith("/workspace/") or not norm.startswith("/"):
                return True
            continue
        if norm == sp or norm.startswith(f"{sp}/") or f"/{sp}/" in norm:
            return True
    return False


def _discover_cut_modules(roots: Sequence[Path], source_paths: Sequence[str]) -> set[str]:
    """Collect top-level Python module/package names belonging to the code under test."""
    modules: set[str] = set()
    for root in roots:
        if not root.is_dir():
            continue
        for raw_sp in source_paths:
            base = root / Path(raw_sp)
            if not base.is_dir():
                continue
            for entry in base.iterdir():
                if entry.name.startswith((".", "_")):
                    continue
                if entry.is_file() and entry.suffix == ".py":
                    modules.add(entry.stem)
                elif entry.is_dir() and any(entry.glob("*.py")):
                    modules.add(entry.name)
    return modules


def is_code_under_test_import_error(
    parsed: ParsedFuzzOutput,
    source_paths: Sequence[str],
    cut_modules: AbstractSet[str],
) -> bool:
    """Return True if a non-artifact failure is caused by importing the code under test."""
    if any(_path_in_source_paths(path, source_paths) for path in parsed.traceback_files):
        return True

    exc_line = parsed.exception_line or ""
    if exc_line.startswith(("ModuleNotFoundError", "ImportError")):
        if parsed.missing_module:
            root_mod = parsed.missing_module.split(".", 1)[0]
            if root_mod in cut_modules:
                return True
        for raw_sp in source_paths:
            sp = raw_sp.replace("\\", "/").strip("/")
            if sp and sp != "." and f"/{sp}/" in exc_line.replace("\\", "/"):
                return True

    return False


def _sanitize_exception_line(line: str) -> str:
    cleaned = line.replace(f"{HIDDEN_FUZZ_REL}/", "").replace(
        f"{HARNESS_DIR_NAME}\\{HIDDEN_FUZZ_NAME}\\", ""
    )
    cleaned = cleaned.replace(f"{HIDDEN_PROPERTIES_REL}/", "").replace(
        f"{HARNESS_DIR_NAME}\\{HIDDEN_PROPERTIES_NAME}\\", ""
    )
    return cleaned


def _find_artifacts(artifacts_dir: Path) -> list[Path]:
    if not artifacts_dir.is_dir():
        return []
    return sorted(
        p for p in artifacts_dir.iterdir() if p.is_file() and p.name.startswith(_ARTIFACT_PREFIXES)
    )


def _artifact_kind(name: str) -> str:
    for prefix in _ARTIFACT_PREFIXES:
        if name.startswith(prefix):
            return prefix.rstrip("-")
    return "crash"


def _build_pythonpath(
    source_paths: Sequence[str],
    *,
    has_properties: bool,
    use_host_sep: bool,
) -> str:
    entries: list[str] = []
    for raw_sp in source_paths:
        norm = raw_sp.replace("\\", "/").strip("/") or "."
        if norm not in entries:
            entries.append(norm)
    if "." not in entries:
        entries.append(".")
    if has_properties and HIDDEN_PROPERTIES_REL not in entries:
        entries.append(HIDDEN_PROPERTIES_REL)
    sep = os.pathsep if use_host_sep else ":"
    return sep.join(entries)


def _try_minimize(
    ctx: GateContext,
    *,
    target_rel: str,
    artifact_name: str,
    original_bytes: bytes,
    env: dict[str, str],
    minimize_timeout_s: float,
) -> tuple[bytes, str]:
    """Try once to shrink a crashing input with libFuzzer ``-minimize_crash=1``."""
    min_dir = ctx.workspace / HARNESS_DIR_NAME / MIN_DIR_NAME
    try:
        _remove_dir_quiet(min_dir)
        min_dir.mkdir(parents=True, exist_ok=True)
        if isinstance(ctx.runner, DockerRunner):
            _grant_container_write_acl(min_dir)

        max_time = max(1, math.ceil(minimize_timeout_s))
        argv = [
            "python",
            target_rel,
            "-minimize_crash=1",
            f"-max_total_time={max_time}",
            f"-seed={ctx.task.fuzz_seed}",
            f"-exact_artifact_path={MIN_ARTIFACT_REL}",
            f"{ARTIFACTS_REL}/{artifact_name}",
        ]
        min_res = ctx.runner.run(argv, timeout_s=minimize_timeout_s, env=env)
        min_detail = _combine_output(min_res.stdout, min_res.stderr)

        chosen = original_bytes
        if not min_res.timed_out and min_res.exit_code == 0:
            exact_path = ctx.workspace / Path(MIN_ARTIFACT_REL)
            candidates: list[Path] = []
            if exact_path.is_file():
                candidates.append(exact_path)
            elif min_dir.is_dir():
                candidates.extend(
                    sorted(
                        p
                        for p in min_dir.iterdir()
                        if p.is_file() and p.name.startswith("minimized-from-")
                    )
                )
            for cand in candidates:
                cand_bytes = cand.read_bytes()
                if len(cand_bytes) < len(chosen):
                    chosen = cand_bytes

        return chosen, min_detail
    except Exception as exc:
        return original_bytes, (
            f"minimization failed ({type(exc).__name__}: {exc}); keeping original input"
        )
    finally:
        with contextlib.suppress(OSError):
            _remove_dir_quiet(min_dir)


class FuzzGate:
    """Run Atheris/libFuzzer targets in ``task.hidden_dir / 'fuzz'``."""

    name: str = "fuzz"

    def __init__(self, *, minimize_timeout_s: float = MINIMIZE_CAP_S) -> None:
        self._minimize_timeout_s = minimize_timeout_s

    def run(self, ctx: GateContext) -> GateResult:
        hidden_fuzz_dir = ctx.task.hidden_dir / "fuzz"
        if not hidden_fuzz_dir.is_dir():
            return GateResult(
                gate=self.name,
                status=Status.ERROR,
                summary=f"missing hidden fuzz directory: {hidden_fuzz_dir}",
            )

        targets = sorted(
            p
            for p in hidden_fuzz_dir.iterdir()
            if p.is_file() and p.suffix == ".py" and p.name != "__init__.py"
        )
        if not targets:
            return GateResult(
                gate=self.name,
                status=Status.ERROR,
                summary=f"no fuzz targets found in {hidden_fuzz_dir}",
            )

        hidden_props_dir = ctx.task.hidden_dir / "properties"
        has_properties = hidden_props_dir.is_dir()
        cut_modules = _discover_cut_modules(
            (ctx.task.repo_dir, ctx.workspace), ctx.task.source_paths
        )
        env = {
            "PYTHONPATH": _build_pythonpath(
                ctx.task.source_paths,
                has_properties=has_properties,
                use_host_sep=isinstance(ctx.runner, LocalRunner),
            )
        }
        max_total_time = max(1, math.ceil(ctx.task.fuzz_max_seconds))
        runner_timeout_s = ctx.task.fuzz_max_seconds + RUNNER_TIMEOUT_GRACE_S

        artifacts_dir = ctx.workspace / HARNESS_DIR_NAME / ARTIFACTS_NAME
        min_dir = ctx.workspace / HARNESS_DIR_NAME / MIN_DIR_NAME

        detail_sections: list[str] = []
        total_runs = 0

        with contextlib.ExitStack() as stack:
            stack.enter_context(hidden_copy(hidden_fuzz_dir, ctx.workspace, HIDDEN_FUZZ_NAME))
            if has_properties:
                stack.enter_context(
                    hidden_copy(hidden_props_dir, ctx.workspace, HIDDEN_PROPERTIES_NAME)
                )
            # Registered last so LIFO removes artifact dirs before hidden_copy removes .harness/.
            stack.callback(_remove_dir_quiet, artifacts_dir)
            stack.callback(_remove_dir_quiet, min_dir)

            for target in targets:
                _remove_dir_quiet(artifacts_dir)
                artifacts_dir.mkdir(parents=True, exist_ok=True)
                if isinstance(ctx.runner, DockerRunner):
                    _grant_container_write_acl(artifacts_dir)
                target_rel = f"{HIDDEN_FUZZ_REL}/{target.name}"

                argv = [
                    "python",
                    target_rel,
                    f"-runs={ctx.task.fuzz_runs}",
                    f"-max_total_time={max_total_time}",
                    f"-seed={ctx.task.fuzz_seed}",
                    f"-timeout={PER_INPUT_TIMEOUT_S}",
                    f"-rss_limit_mb={RSS_LIMIT_MB}",
                    f"-artifact_prefix={ARTIFACTS_REL}/",
                    "-print_final_stats=1",
                ]
                res = ctx.runner.run(argv, timeout_s=runner_timeout_s, env=env)
                parsed = parse_fuzz_output(res.stdout, res.stderr)
                target_detail = _combine_output(res.stdout, res.stderr)
                detail_sections.append(f"=== {target.name} ===\n{target_detail}")

                if parsed.runs is not None:
                    total_runs += parsed.runs

                if res.timed_out:
                    return GateResult(
                        gate=self.name,
                        status=Status.ERROR,
                        summary=f"{target.name} timed out after {runner_timeout_s:g}s",
                        detail="\n\n".join(detail_sections),
                    )

                artifacts = _find_artifacts(artifacts_dir)
                if artifacts:
                    artifact = artifacts[0]
                    raw_bytes = artifact.read_bytes()
                    kind = _artifact_kind(artifact.name)
                    final_bytes = raw_bytes
                    detail_sections.append(
                        f"--- artifact ({artifact.name}, {len(raw_bytes)} bytes) ---\n{raw_bytes!r}"
                    )

                    if kind == "crash":
                        shrunk, min_detail = _try_minimize(
                            ctx,
                            target_rel=target_rel,
                            artifact_name=artifact.name,
                            original_bytes=raw_bytes,
                            env=env,
                            minimize_timeout_s=self._minimize_timeout_s,
                        )
                        if min_detail:
                            detail_sections.append(f"--- minimize ---\n{min_detail}")
                        if len(shrunk) < len(raw_bytes):
                            final_bytes = shrunk
                            detail_sections.append(
                                f"--- minimized ({len(shrunk)} bytes) ---\n{shrunk!r}"
                            )

                    cause = parsed.exception_line or parsed.summary_line
                    if cause:
                        cause = _sanitize_exception_line(cause)
                        feedback = _cap_chars(f"{cause}\n{FIX_GUIDANCE}", MAX_FEEDBACK_CHARS)
                    else:
                        feedback = FIX_GUIDANCE

                    runs_note = f" after {parsed.runs} runs" if parsed.runs is not None else ""
                    return GateResult(
                        gate=self.name,
                        status=Status.FAIL,
                        summary=f"{target.name} failed ({kind}{runs_note})",
                        feedback=feedback,
                        counterexample=format_bytes_counterexample(final_bytes),
                        detail="\n\n".join(detail_sections),
                    )

                if res.exit_code != 0:
                    if is_code_under_test_import_error(parsed, ctx.task.source_paths, cut_modules):
                        cause = parsed.exception_line or "failed to import code under test"
                        cause = _sanitize_exception_line(cause)
                        return GateResult(
                            gate=self.name,
                            status=Status.FAIL,
                            summary=f"{target.name} failed to import code under test",
                            feedback=_cap_chars(f"{cause}\n{FIX_GUIDANCE}", MAX_FEEDBACK_CHARS),
                            detail="\n\n".join(detail_sections),
                        )
                    return GateResult(
                        gate=self.name,
                        status=Status.ERROR,
                        summary=(
                            f"{target.name} exited with code {res.exit_code} without an artifact"
                        ),
                        detail="\n\n".join(detail_sections),
                    )

        target_noun = "target" if len(targets) == 1 else "targets"
        return GateResult(
            gate=self.name,
            status=Status.PASS,
            summary=f"fuzzing passed ({total_runs} runs across {len(targets)} {target_noun})",
            detail="\n\n".join(detail_sections),
        )
