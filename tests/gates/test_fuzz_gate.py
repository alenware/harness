from __future__ import annotations

import ast
import dataclasses
import re
import shutil
import subprocess
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

import pytest

from harness.contracts import CommandResult, GateContext, Status
from harness.gates.fuzz import (
    MAX_COUNTEREXAMPLE_BYTES,
    FuzzGate,
    _grant_container_write_acl,
    format_bytes_counterexample,
    is_code_under_test_import_error,
    parse_fuzz_output,
)
from harness.gates.pipeline import build_gates, run_gates
from harness.gates.properties import FIX_GUIDANCE
from harness.runners.docker import DockerRunner, SandboxError
from harness.tasks import load_task
from harness.workspace import apply_overlay, create_workspace

FIXTURE_TASK = Path(__file__).parent.parent / "fixtures" / "tasks" / "02-truncate"

# Recorded from real Atheris 3.1.0 + libFuzzer inside harness-gates:local.
SAMPLE_ATHERIS_CRASH_STDOUT = (
    "\n === Uncaught Python exception: ===\n"
    "AssertionError: encoded length 44 exceeds budget 11\n"
    "Traceback (most recent call last):\n"
    '  File "/usr/local/lib/python3.12/site-packages/hypothesis/core.py",'
    " line 2393, in fuzz_one_input\n"
    "    state.execute_once(data)\n"
    '  File "/workspace/.harness/hidden_properties/test_props.py",'
    " line 26, in test_fits_budget\n"
    '    assert encoded_len <= budget, f"encoded length {encoded_len}"  # SECRET_LINE\n'
    "           ^^^^^^^^^^^^^^^^^^^^^\n"
    "AssertionError: encoded length 44 exceeds budget 11\n"
)

SAMPLE_ATHERIS_CRASH_STDERR = (
    "INFO: Instrumenting truncate_pkg\n"
    "INFO: Instrumenting truncate_pkg.truncate\n"
    "INFO: Using built-in libfuzzer\n"
    "INFO: Seed: 1\n"
    "#2\tINITED exec/s: 0 rss: 58Mb\n"
    "#41\tNEW    cov: 5 ft: 5 corp: 4/7b lim: 4 exec/s: 0 rss: 58Mb\n"
    "==1== ERROR: libFuzzer: fuzz target exited\n"
    "SUMMARY: libFuzzer: fuzz target exited\n"
    "artifact_prefix='.harness/fuzz-artifacts/'; Test unit written to "
    ".harness/fuzz-artifacts/crash-817250d0ae00e7b3dd888f25aca4721ec8849399\n"
    "stat::number_of_executed_units: 6941\n"
    "stat::average_exec_per_sec:     6941\n"
    "stat::peak_rss_mb:              59\n"
)

SAMPLE_ATHERIS_OK_STDERR = (
    "INFO: Instrumenting truncate_pkg\n"
    "INFO: Using built-in libfuzzer\n"
    "INFO: Seed: 1\n"
    "#5000\tDONE   cov: 10 ft: 15 corp: 6/38b lim: 29 exec/s: 5000 rss: 59Mb\n"
    "Done 5000 runs in 1 second(s)\n"
    "stat::number_of_executed_units: 5000\n"
    "stat::average_exec_per_sec:     5000\n"
    "stat::peak_rss_mb:              59\n"
)

SAMPLE_ATHERIS_TIMEOUT_STDERR = (
    "INFO: Using built-in libfuzzer\n"
    "INFO: Seed: 1\n"
    "Current thread 0x00007ccfa5d62340 (most recent call first):\n"
    '  File "/workspace/.harness/hidden_fuzz/fuzz_hang.py", line 3 in TestOneInput\n'
    "ALARM: working on the last Unit for 4 seconds\n"
    "artifact_prefix='.harness/fuzz-artifacts/'; Test unit written to "
    ".harness/fuzz-artifacts/timeout-da39a3ee5e6b4b0d3255bfef95601890afd80709\n"
    "==1== ERROR: libFuzzer: timeout after 4 seconds\n"
    "SUMMARY: libFuzzer: timeout\n"
    "stat::number_of_executed_units: 1\n"
)

SAMPLE_SYNTAX_ERROR_STDERR = """\
  File "/workspace/.harness/hidden_fuzz/fuzz_syntax.py", line 1
    def broken(:
               ^
SyntaxError: invalid syntax
"""

SAMPLE_TARGET_IMPORT_ERROR_STDERR = """\
Traceback (most recent call last):
  File "/workspace/.harness/hidden_fuzz/fuzz_bad.py", line 1, in <module>
    import nonexistent_harness_helper_xyz
ModuleNotFoundError: No module named 'nonexistent_harness_helper_xyz'
"""

SAMPLE_CUT_INNER_IMPORT_ERROR_STDERR = """\
Traceback (most recent call last):
  File "/workspace/.harness/hidden_fuzz/fuzz_truncate.py", line 8, in <module>
    from truncate_pkg import truncate
  File "/workspace/src/truncate_pkg/__init__.py", line 3, in <module>
    from truncate_pkg.truncate import truncate
  File "/workspace/src/truncate_pkg/truncate.py", line 1, in <module>
    import nonexistent_dep_in_cut
ModuleNotFoundError: No module named 'nonexistent_dep_in_cut'
"""

SAMPLE_CUT_DELETED_PKG_STDERR = """\
Traceback (most recent call last):
  File "/workspace/.harness/hidden_fuzz/fuzz_truncate.py", line 8, in <module>
    from truncate_pkg import truncate
ModuleNotFoundError: No module named 'truncate_pkg'
"""


def _setup_workspace(tmp_path: Path, *, overlay: str | None = None) -> tuple[Path, Path]:
    task_dir = tmp_path / "02-truncate"
    shutil.copytree(FIXTURE_TASK, task_dir)
    task = load_task(task_dir)
    ws = create_workspace(task, tmp_path / "ws")
    if overlay is not None:
        apply_overlay(ws, task.root / overlay)
    return task_dir, ws


# ------------------------------------------------------------ parser unit tests


def test_parse_fuzz_output_crash_sample() -> None:
    parsed = parse_fuzz_output(SAMPLE_ATHERIS_CRASH_STDOUT, SAMPLE_ATHERIS_CRASH_STDERR)

    assert parsed.runs == 6941
    assert parsed.exception_line == "AssertionError: encoded length 44 exceeds budget 11"
    assert parsed.summary_line == "libFuzzer: fuzz target exited"
    assert (
        parsed.artifact_path
        == ".harness/fuzz-artifacts/crash-817250d0ae00e7b3dd888f25aca4721ec8849399"
    )
    assert "SECRET_LINE" not in (parsed.exception_line or "")


def test_parse_fuzz_output_pass_timeout_and_fallbacks() -> None:
    passed = parse_fuzz_output("", SAMPLE_ATHERIS_OK_STDERR)
    assert passed.runs == 5000
    assert passed.exception_line is None
    assert passed.artifact_path is None

    timed = parse_fuzz_output("", SAMPLE_ATHERIS_TIMEOUT_STDERR)
    assert timed.runs == 1
    assert timed.summary_line == "libFuzzer: timeout"
    assert timed.artifact_path is not None
    assert "timeout-" in timed.artifact_path

    done_only = parse_fuzz_output("", "Done 1234 runs in 2 second(s)\n")
    assert done_only.runs == 1234

    step_only = parse_fuzz_output("", "#77\tNEW cov: 3\n")
    assert step_only.runs == 77


def test_format_bytes_counterexample_utf8_non_utf8_and_truncation() -> None:
    utf8 = format_bytes_counterexample(b"hello \xc3\xa9")
    assert utf8.startswith("b'hello \\xc3\\xa9' (8 bytes)")
    assert "utf-8: 'hello é'" in utf8

    raw = format_bytes_counterexample(b"\xff\xfe\x00")
    assert raw == r"b'\xff\xfe\x00' (3 bytes)"
    assert "utf-8:" not in raw

    big = b"x" * (MAX_COUNTEREXAMPLE_BYTES + 100)
    capped = format_bytes_counterexample(big)
    assert f"truncated to {MAX_COUNTEREXAMPLE_BYTES} of {len(big)} bytes" in capped
    assert "utf-8:" in capped


def test_import_error_classification_separates_target_from_code_under_test() -> None:
    source_paths = ("src",)
    cut_modules = {"truncate_pkg"}

    syn = parse_fuzz_output("", SAMPLE_SYNTAX_ERROR_STDERR)
    assert syn.exception_line == "SyntaxError: invalid syntax"
    assert not is_code_under_test_import_error(syn, source_paths, cut_modules)

    target_imp = parse_fuzz_output("", SAMPLE_TARGET_IMPORT_ERROR_STDERR)
    assert not is_code_under_test_import_error(target_imp, source_paths, cut_modules)

    cut_inner = parse_fuzz_output("", SAMPLE_CUT_INNER_IMPORT_ERROR_STDERR)
    assert is_code_under_test_import_error(cut_inner, source_paths, cut_modules)

    cut_deleted = parse_fuzz_output("", SAMPLE_CUT_DELETED_PKG_STDERR)
    assert is_code_under_test_import_error(cut_deleted, source_paths, cut_modules)

    # SyntaxError in code under test during import -> FAIL; inside hidden_properties -> ERROR.
    cut_syntax = parse_fuzz_output(
        "",
        "Traceback (most recent call last):\n"
        '  File "/workspace/.harness/hidden_fuzz/fuzz_truncate.py", line 8, in <module>\n'
        "    from truncate_pkg import truncate\n"
        '  File "C:\\repo\\src\\truncate_pkg\\truncate.py", line 1\n'
        "    def truncate(:\n"
        "                 ^\n"
        "SyntaxError: invalid syntax\n",
    )
    assert is_code_under_test_import_error(cut_syntax, source_paths, cut_modules)

    hidden_props_err = parse_fuzz_output(
        "",
        "Traceback (most recent call last):\n"
        '  File "/workspace/.harness/hidden_fuzz/fuzz_truncate.py", line 9, in <module>\n'
        "    from test_props import test_fits\n"
        '  File "/workspace/.harness/hidden_properties/test_props.py", line 1, in <module>\n'
        "    import missing_prop_helper\n"
        "ModuleNotFoundError: No module named 'missing_prop_helper'\n",
    )
    assert not is_code_under_test_import_error(hidden_props_err, source_paths, cut_modules)
    assert not is_code_under_test_import_error(hidden_props_err, (".",), cut_modules)

    # Module-level stdlib call raising inside code under test -> FAIL (deepest frame is stdlib).
    cut_stdlib_err = parse_fuzz_output(
        "",
        "Traceback (most recent call last):\n"
        '  File "/workspace/.harness/hidden_fuzz/fuzz_truncate.py", line 8, in <module>\n'
        "    from truncate_pkg import truncate\n"
        '  File "/workspace/src/truncate_pkg/__init__.py", line 3, in <module>\n'
        "    from truncate_pkg.truncate import truncate\n"
        '  File "/workspace/src/truncate_pkg/truncate.py", line 4, in <module>\n'
        '    _CONFIG = json.loads("{bad")\n'
        '  File "/usr/local/lib/python3.12/json/__init__.py", line 346, in loads\n'
        "    return _default_decoder.decode(s)\n"
        '  File "/usr/local/lib/python3.12/json/decoder.py", line 337, in decode\n'
        "    obj, end = self.raw_decode(s, idx=_w(s, 0).end())\n"
        "json.decoder.JSONDecodeError: Expecting property name enclosed in double quotes\n",
    )
    assert is_code_under_test_import_error(cut_stdlib_err, source_paths, cut_modules)

    # Control: hidden target itself failing inside stdlib -> still ERROR.
    target_stdlib_err = parse_fuzz_output(
        "",
        "Traceback (most recent call last):\n"
        '  File "/workspace/.harness/hidden_fuzz/fuzz_truncate.py", line 4, in <module>\n'
        '    json.loads("{bad")\n'
        '  File "/usr/local/lib/python3.12/json/__init__.py", line 346, in loads\n'
        "    return _default_decoder.decode(s)\n"
        '  File "/usr/local/lib/python3.12/json/decoder.py", line 337, in decode\n'
        "    obj, end = self.raw_decode(s, idx=_w(s, 0).end())\n"
        "json.decoder.JSONDecodeError: Expecting property name enclosed in double quotes\n",
    )
    assert not is_code_under_test_import_error(target_stdlib_err, source_paths, cut_modules)
    assert not is_code_under_test_import_error(target_stdlib_err, (".",), cut_modules)


def test_fuzz_stdout_cannot_spoof_libfuzzer_markers(tmp_path: Path) -> None:
    spoof_marker = "SPOOF_LIBFUZZER_MARKER_771"
    spoof_stdout = (
        f"SUMMARY: {spoof_marker}\n"
        "stat::number_of_executed_units: 999999\n"
        f"artifact_prefix='.harness/fuzz-artifacts/'; Test unit written to "
        f".harness/fuzz-artifacts/{spoof_marker}\n"
    )
    real_stderr = (
        "INFO: Using built-in libfuzzer\n"
        "==1== ERROR: libFuzzer: timeout after 5 seconds\n"
        "SUMMARY: libFuzzer: timeout\n"
        "artifact_prefix='.harness/fuzz-artifacts/'; Test unit written to "
        ".harness/fuzz-artifacts/timeout-real\n"
        "stat::number_of_executed_units: 17\n"
    )

    parsed = parse_fuzz_output(spoof_stdout, real_stderr)
    assert parsed.runs == 17
    assert parsed.summary_line == "libFuzzer: timeout"
    assert parsed.artifact_path == ".harness/fuzz-artifacts/timeout-real"
    assert spoof_marker not in (parsed.summary_line or "")
    assert spoof_marker not in (parsed.artifact_path or "")

    # Even when stderr has no stats, stdout stats must not be used.
    stdout_only_parsed = parse_fuzz_output(spoof_stdout, "INFO: nothing here\n")
    assert stdout_only_parsed.runs is None
    assert stdout_only_parsed.summary_line is None
    assert stdout_only_parsed.artifact_path is None

    task_dir, ws = _setup_workspace(tmp_path, overlay="planted")
    task = load_task(task_dir)

    class _SpoofStdoutRunner:
        def run(
            self,
            argv: Sequence[str],
            *,
            cwd: str = ".",
            timeout_s: float = 60.0,
            env: Mapping[str, str] | None = None,
        ) -> CommandResult:
            art = ws / ".harness" / "fuzz-artifacts" / "timeout-real"
            art.write_bytes(b"hang")
            return CommandResult(tuple(argv), 70, spoof_stdout, real_stderr, 0.2)

    res = FuzzGate().run(GateContext(task=task, workspace=ws, runner=_SpoofStdoutRunner()))
    assert res.status is Status.FAIL
    assert "17 runs" in res.summary
    assert "libFuzzer: timeout" in res.feedback
    assert spoof_marker in res.detail
    assert spoof_marker not in res.summary
    assert spoof_marker not in res.feedback
    assert res.counterexample is not None
    assert spoof_marker not in res.counterexample
    assert not (ws / ".harness").exists()


# ------------------------------------------------------- gate unit tests (fast)


def test_fuzz_gate_minimization_uses_shrunk_input_and_falls_back_when_failed(
    tmp_path: Path,
) -> None:
    task_dir, ws = _setup_workspace(tmp_path, overlay="planted")
    task = load_task(task_dir)

    # Case 1: minimization produces a smaller input -> counterexample uses shrunk bytes.
    class _ShrinkingRunner:
        def __init__(self) -> None:
            self.calls: list[tuple[str, ...]] = []

        def run(
            self,
            argv: Sequence[str],
            *,
            cwd: str = ".",
            timeout_s: float = 60.0,
            env: Mapping[str, str] | None = None,
        ) -> CommandResult:
            self.calls.append(tuple(argv))
            if "-minimize_crash=1" in argv:
                min_path = ws / ".harness" / "fuzz-min" / "minimized"
                min_path.write_bytes(b"short")
                return CommandResult(tuple(argv), 0, "", "CRASH_MIN: shrunk\n", 0.2)
            art = ws / ".harness" / "fuzz-artifacts" / "crash-abc"
            art.write_bytes(b"very-long-crashing-input-bytes")
            return CommandResult(
                tuple(argv), 77, SAMPLE_ATHERIS_CRASH_STDOUT, SAMPLE_ATHERIS_CRASH_STDERR, 0.5
            )

    runner_ok = _ShrinkingRunner()
    res_shrunk = FuzzGate().run(GateContext(task=task, workspace=ws, runner=runner_ok))
    assert res_shrunk.status is Status.FAIL
    assert len(runner_ok.calls) == 2
    assert "-minimize_crash=1" in runner_ok.calls[1]
    assert res_shrunk.counterexample is not None
    assert res_shrunk.counterexample.startswith("b'short' (5 bytes)")
    assert "6941 runs" in res_shrunk.summary
    assert "very-long-crashing-input-bytes" in res_shrunk.detail
    assert not (ws / ".harness").exists()

    # Case 2: minimization fails -> keeps original crashing bytes.
    class _FailingMinRunner:
        def run(
            self,
            argv: Sequence[str],
            *,
            cwd: str = ".",
            timeout_s: float = 60.0,
            env: Mapping[str, str] | None = None,
        ) -> CommandResult:
            if "-minimize_crash=1" in argv:
                return CommandResult(tuple(argv), 1, "", "minimize unsupported\n", 0.1)
            art = ws / ".harness" / "fuzz-artifacts" / "crash-def"
            art.write_bytes(b"\xfforiginal")
            return CommandResult(
                tuple(argv), 77, SAMPLE_ATHERIS_CRASH_STDOUT, SAMPLE_ATHERIS_CRASH_STDERR, 0.5
            )

    res_fallback = FuzzGate().run(GateContext(task=task, workspace=ws, runner=_FailingMinRunner()))
    assert res_fallback.status is Status.FAIL
    assert res_fallback.counterexample == r"b'\xfforiginal' (9 bytes)"
    assert not (ws / ".harness").exists()

    # Case 3: oom-* artifact does not invoke minimization and returns FAIL.
    class _OomRunner:
        def __init__(self) -> None:
            self.calls: list[tuple[str, ...]] = []

        def run(
            self,
            argv: Sequence[str],
            *,
            cwd: str = ".",
            timeout_s: float = 60.0,
            env: Mapping[str, str] | None = None,
        ) -> CommandResult:
            self.calls.append(tuple(argv))
            art = ws / ".harness" / "fuzz-artifacts" / "oom-1234"
            art.write_bytes(b"oom-payload")
            return CommandResult(
                tuple(argv),
                71,
                "",
                "SUMMARY: libFuzzer: out-of-memory\nstat::number_of_executed_units: 12\n",
                0.3,
            )

    oom_runner = _OomRunner()
    res_oom = FuzzGate().run(GateContext(task=task, workspace=ws, runner=oom_runner))
    assert res_oom.status is Status.FAIL
    assert len(oom_runner.calls) == 1
    assert "oom after 12 runs" in res_oom.summary
    assert "libFuzzer: out-of-memory" in res_oom.feedback
    assert res_oom.counterexample is not None
    assert res_oom.counterexample.startswith("b'oom-payload'")
    assert not (ws / ".harness").exists()


def test_fuzz_gate_minimization_exception_and_nonzero_with_file_keep_original(
    tmp_path: Path,
) -> None:
    task_dir, ws = _setup_workspace(tmp_path, overlay="planted")
    task = load_task(task_dir)

    # (a) Runner raises during minimization -> gate still returns FAIL with original bytes.
    class _RaisingMinRunner:
        def run(
            self,
            argv: Sequence[str],
            *,
            cwd: str = ".",
            timeout_s: float = 60.0,
            env: Mapping[str, str] | None = None,
        ) -> CommandResult:
            if "-minimize_crash=1" in argv:
                raise RuntimeError("minimizer exploded")
            art = ws / ".harness" / "fuzz-artifacts" / "crash-raise"
            art.write_bytes(b"original-crash-input")
            return CommandResult(
                tuple(argv), 77, SAMPLE_ATHERIS_CRASH_STDOUT, SAMPLE_ATHERIS_CRASH_STDERR, 0.5
            )

    res_exc = FuzzGate().run(GateContext(task=task, workspace=ws, runner=_RaisingMinRunner()))
    assert res_exc.status is Status.FAIL
    assert res_exc.counterexample is not None
    assert res_exc.counterexample.startswith("b'original-crash-input' (20 bytes)")
    assert "minimization failed" in res_exc.detail
    assert "minimizer exploded" in res_exc.detail
    assert not (ws / ".harness").exists()

    # (b) Minimizer exits non-zero after writing a smaller file -> ignore file, keep original.
    class _NonZeroWritingMinRunner:
        def run(
            self,
            argv: Sequence[str],
            *,
            cwd: str = ".",
            timeout_s: float = 60.0,
            env: Mapping[str, str] | None = None,
        ) -> CommandResult:
            if "-minimize_crash=1" in argv:
                min_path = ws / ".harness" / "fuzz-min" / "minimized"
                min_path.write_bytes(b"x")
                return CommandResult(tuple(argv), 1, "", "minimize exited nonzero\n", 0.1)
            art = ws / ".harness" / "fuzz-artifacts" / "crash-nonzero"
            art.write_bytes(b"original-crash-input")
            return CommandResult(
                tuple(argv), 77, SAMPLE_ATHERIS_CRASH_STDOUT, SAMPLE_ATHERIS_CRASH_STDERR, 0.5
            )

    res_nz = FuzzGate().run(GateContext(task=task, workspace=ws, runner=_NonZeroWritingMinRunner()))
    assert res_nz.status is Status.FAIL
    assert res_nz.counterexample is not None
    assert res_nz.counterexample.startswith("b'original-crash-input' (20 bytes)")
    assert not (ws / ".harness").exists()


def test_fuzz_gate_min_dir_cleanup_permission_error_keeps_crash_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_dir, ws = _setup_workspace(tmp_path, overlay="planted")
    task = load_task(task_dir)
    min_dir = ws / ".harness" / "fuzz-min"
    original_bytes = b"original-crash-input"

    class _FailingMinRunner:
        def run(
            self,
            argv: Sequence[str],
            *,
            cwd: str = ".",
            timeout_s: float = 60.0,
            env: Mapping[str, str] | None = None,
        ) -> CommandResult:
            if "-minimize_crash=1" in argv:
                return CommandResult(tuple(argv), 1, "", "minimize unsupported\n", 0.1)
            art = ws / ".harness" / "fuzz-artifacts" / "crash-perm"
            art.write_bytes(original_bytes)
            return CommandResult(
                tuple(argv), 77, SAMPLE_ATHERIS_CRASH_STDOUT, SAMPLE_ATHERIS_CRASH_STDERR, 0.5
            )

    real_rmtree = shutil.rmtree
    min_dir_removals = 0

    def _flaky_rmtree(
        path: str | Path,
        ignore_errors: bool = False,
        *,
        onexc: Callable[[Callable[[str], object], str, BaseException], object] | None = None,
    ) -> None:
        nonlocal min_dir_removals
        if Path(path) == min_dir:
            min_dir_removals += 1
            if min_dir_removals == 1:
                raise PermissionError("locked fuzz-min")
        if onexc is not None:
            real_rmtree(path, ignore_errors=ignore_errors, onexc=onexc)
        else:
            real_rmtree(path, ignore_errors=ignore_errors)

    monkeypatch.setattr(shutil, "rmtree", _flaky_rmtree)

    verdict = run_gates(
        GateContext(task=task, workspace=ws, runner=_FailingMinRunner()),
        [FuzzGate()],
    )
    assert not verdict.infra_error
    res = verdict.results[0]
    assert res.status is Status.FAIL
    assert res.counterexample == format_bytes_counterexample(original_bytes)
    assert min_dir_removals == 2
    assert not (ws / ".harness").exists()


def test_fuzz_gate_submission_stdlib_import_error_is_fail_target_is_error(
    tmp_path: Path,
) -> None:
    task_dir, ws = _setup_workspace(tmp_path, overlay="oracle")
    task = load_task(task_dir)

    cut_stderr = (
        "Traceback (most recent call last):\n"
        '  File "/workspace/.harness/hidden_fuzz/fuzz_truncate.py", line 8, in <module>\n'
        "    from truncate_pkg import truncate\n"
        '  File "/workspace/src/truncate_pkg/truncate.py", line 3, in <module>\n'
        '    json.loads("{bad")\n'
        '  File "/usr/local/lib/python3.12/json/decoder.py", line 337, in decode\n'
        "    obj, end = self.raw_decode(s, idx=_w(s, 0).end())\n"
        "json.decoder.JSONDecodeError: Expecting property name\n"
    )
    target_stderr = (
        "Traceback (most recent call last):\n"
        '  File "/workspace/.harness/hidden_fuzz/fuzz_truncate.py", line 4, in <module>\n'
        '    json.loads("{bad")\n'
        '  File "/usr/local/lib/python3.12/json/decoder.py", line 337, in decode\n'
        "    obj, end = self.raw_decode(s, idx=_w(s, 0).end())\n"
        "json.decoder.JSONDecodeError: Expecting property name\n"
    )

    class _StaticErrRunner:
        def __init__(self, stderr: str) -> None:
            self._stderr = stderr

        def run(
            self,
            argv: Sequence[str],
            *,
            cwd: str = ".",
            timeout_s: float = 60.0,
            env: Mapping[str, str] | None = None,
        ) -> CommandResult:
            return CommandResult(tuple(argv), 1, "", self._stderr, 0.1)

    fail_res = FuzzGate().run(
        GateContext(task=task, workspace=ws, runner=_StaticErrRunner(cut_stderr))
    )
    assert fail_res.status is Status.FAIL
    assert "JSONDecodeError" in fail_res.feedback

    err_res = FuzzGate().run(
        GateContext(task=task, workspace=ws, runner=_StaticErrRunner(target_stderr))
    )
    assert err_res.status is Status.ERROR
    assert err_res.feedback == ""


def test_fuzz_gate_multiple_targets_without_properties_and_cleanup_on_exception(
    tmp_path: Path,
) -> None:
    task_dir, ws = _setup_workspace(tmp_path, overlay="oracle")
    shutil.rmtree(task_dir / "hidden" / "properties")
    (task_dir / "hidden" / "fuzz" / "fuzz_aaa.py").write_text("# first\n", encoding="utf-8")
    task = load_task(task_dir)

    class _PassTwoTargetsRunner:
        def __init__(self) -> None:
            self.targets: list[str] = []
            self.envs: list[Mapping[str, str] | None] = []

        def run(
            self,
            argv: Sequence[str],
            *,
            cwd: str = ".",
            timeout_s: float = 60.0,
            env: Mapping[str, str] | None = None,
        ) -> CommandResult:
            self.targets.append(argv[1])
            self.envs.append(env)
            return CommandResult(tuple(argv), 0, "", "stat::number_of_executed_units: 250\n", 0.1)

    pass_runner = _PassTwoTargetsRunner()
    res = FuzzGate().run(GateContext(task=task, workspace=ws, runner=pass_runner))
    assert res.status is Status.PASS
    assert pass_runner.targets == [
        ".harness/hidden_fuzz/fuzz_aaa.py",
        ".harness/hidden_fuzz/fuzz_truncate.py",
    ]
    assert "500 runs across 2 targets" in res.summary
    assert pass_runner.envs[0] is not None
    assert "hidden_properties" not in pass_runner.envs[0]["PYTHONPATH"]
    assert not (ws / ".harness").exists()

    class _BoomRunner:
        def run(
            self,
            argv: Sequence[str],
            *,
            cwd: str = ".",
            timeout_s: float = 60.0,
            env: Mapping[str, str] | None = None,
        ) -> CommandResult:
            raise RuntimeError("runner exploded")

    with pytest.raises(RuntimeError, match="runner exploded"):
        FuzzGate().run(GateContext(task=task, workspace=ws, runner=_BoomRunner()))
    assert not (ws / ".harness").exists()


def test_grant_container_write_acl_invokes_setfacl_when_uid_differs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os

    target_dir = tmp_path / "artifacts"
    target_dir.mkdir()
    calls: list[list[str]] = []

    def _fake_run(argv: Sequence[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        calls.append(list(argv))
        return subprocess.CompletedProcess(list(argv), 0, "", "")

    monkeypatch.setattr(os, "geteuid", lambda: 1001, raising=False)
    monkeypatch.setattr(shutil, "which", lambda _name: "/usr/bin/setfacl")
    monkeypatch.setattr(subprocess, "run", _fake_run)

    _grant_container_write_acl(target_dir)
    assert calls == [
        [
            "/usr/bin/setfacl",
            "-m",
            "u:1000:rwx,d:u:1000:rwx,d:u:1001:rwx",
            str(target_dir),
        ]
    ]

    # No-op when host uid already matches container uid 1000.
    calls.clear()
    monkeypatch.setattr(os, "geteuid", lambda: 1000, raising=False)
    _grant_container_write_acl(target_dir)
    assert calls == []


def test_grant_container_write_acl_raises_sandbox_error_when_missing_or_failed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os

    target_dir = tmp_path / "artifacts"
    target_dir.mkdir()
    monkeypatch.setattr(os, "geteuid", lambda: 1001, raising=False)

    # Missing setfacl -> SandboxError.
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    with pytest.raises(SandboxError, match="setfacl"):
        _grant_container_write_acl(target_dir)

    # Non-zero exit code -> SandboxError with stderr detail.
    monkeypatch.setattr(shutil, "which", lambda _name: "/usr/bin/setfacl")

    def _nonzero_run(argv: Sequence[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(list(argv), 1, "", "Operation not supported\n")

    monkeypatch.setattr(subprocess, "run", _nonzero_run)
    with pytest.raises(SandboxError, match="Operation not supported"):
        _grant_container_write_acl(target_dir)

    # Timeout -> SandboxError.
    def _timeout_run(argv: Sequence[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        raise subprocess.TimeoutExpired(list(argv), 5.0)

    monkeypatch.setattr(subprocess, "run", _timeout_run)
    with pytest.raises(SandboxError, match="setfacl"):
        _grant_container_write_acl(target_dir)

    # Through run_gates with DockerRunner when setfacl is missing -> ERROR and .harness cleaned up.
    task_dir, ws = _setup_workspace(tmp_path / "gate_case", overlay="oracle")
    task = load_task(task_dir)
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    ctx = GateContext(task=task, workspace=ws, runner=DockerRunner(ws))
    verdict = run_gates(ctx, [FuzzGate()])
    assert verdict.infra_error
    assert verdict.results[0].status is Status.ERROR
    assert "SandboxError" in verdict.results[0].summary
    assert "setfacl" in verdict.results[0].summary
    assert not (ws / ".harness").exists()


def test_fuzz_gate_runner_timeout_and_missing_dir_are_error(tmp_path: Path) -> None:
    task_dir, ws = _setup_workspace(tmp_path)
    task = load_task(task_dir)

    class _TimeoutRunner:
        def __init__(self) -> None:
            self.seen_timeout: float | None = None

        def run(
            self,
            argv: Sequence[str],
            *,
            cwd: str = ".",
            timeout_s: float = 60.0,
            env: Mapping[str, str] | None = None,
        ) -> CommandResult:
            self.seen_timeout = timeout_s
            return CommandResult(tuple(argv), -1, "", "", timeout_s, timed_out=True)

    tr = _TimeoutRunner()
    timeout_res = FuzzGate().run(GateContext(task=task, workspace=ws, runner=tr))
    assert timeout_res.status is Status.ERROR
    assert tr.seen_timeout == task.fuzz_max_seconds + 30.0
    assert "timed out" in timeout_res.summary
    assert not (ws / ".harness").exists()

    # Empty fuzz directory is ERROR.
    for target in (task_dir / "hidden" / "fuzz").glob("*.py"):
        target.unlink()
    empty_res = FuzzGate().run(GateContext(task=task, workspace=ws, runner=tr))
    assert empty_res.status is Status.ERROR
    assert "no fuzz targets" in empty_res.summary

    # Missing fuzz directory is ERROR.
    shutil.rmtree(task_dir / "hidden" / "fuzz")
    missing_res = FuzzGate().run(GateContext(task=task, workspace=ws, runner=tr))
    assert missing_res.status is Status.ERROR
    assert "missing" in missing_res.summary


# --------------------------------------------------- Docker integration tests


@pytest.mark.docker
def test_oracle_passes_all_five_gates(tmp_path: Path) -> None:
    task_dir, ws = _setup_workspace(tmp_path, overlay="oracle")
    task = load_task(task_dir)
    ctx = GateContext(task=task, workspace=ws, runner=DockerRunner(ws))

    verdict = run_gates(ctx, build_gates(task))

    assert verdict.passed is True
    assert not verdict.infra_error
    assert [r.gate for r in verdict.results] == [
        "protected",
        "tests",
        "types",
        "properties",
        "fuzz",
    ]
    assert "20000 runs" in verdict.results[4].summary
    assert not (ws / ".harness").exists()


@pytest.mark.docker
def test_planted_skip_properties_fails_fuzz_with_bytes_literal_and_runs(tmp_path: Path) -> None:
    task_dir, ws = _setup_workspace(tmp_path, overlay="planted")
    task = dataclasses.replace(
        load_task(task_dir),
        gate_order=("protected", "tests", "types", "fuzz"),
    )
    ctx = GateContext(task=task, workspace=ws, runner=DockerRunner(ws))

    verdict = run_gates(ctx, build_gates(task))

    assert not verdict.passed
    assert not verdict.infra_error
    assert [r.gate for r in verdict.results] == ["protected", "tests", "types", "fuzz"]
    assert all(r.status is Status.PASS for r in verdict.results[:3])
    fuzz_res = verdict.results[3]
    assert fuzz_res.status is Status.FAIL
    assert fuzz_res.counterexample is not None
    first_line = fuzz_res.counterexample.splitlines()[0]
    literal_part, sep, _rest = first_line.rpartition(" (")
    assert sep == " ("
    parsed_bytes = ast.literal_eval(literal_part)
    assert isinstance(parsed_bytes, bytes)
    runs_match = re.search(r"\b(\d+)\s+runs\b", fuzz_res.summary)
    assert runs_match is not None
    assert int(runs_match.group(1)) > 0
    assert FIX_GUIDANCE in fuzz_res.feedback
    assert not (ws / ".harness").exists()


@pytest.mark.docker
def test_fuzz_plain_test_one_input_target_works(tmp_path: Path) -> None:
    task_dir, ws = _setup_workspace(tmp_path, overlay="oracle")
    fuzz_dir = task_dir / "hidden" / "fuzz"
    for f in fuzz_dir.glob("*.py"):
        f.unlink()
    (fuzz_dir / "fuzz_plain.py").write_text(
        "import sys\n"
        "import atheris\n"
        "with atheris.instrument_imports():\n"
        "    from truncate_pkg import truncate\n"
        "def TestOneInput(data: bytes) -> None:\n"
        "    if not data:\n"
        "        return\n"
        "    max_bytes = data[0]\n"
        "    text = data[1:].decode('utf-8', errors='ignore')\n"
        "    out = truncate(text, max_bytes)\n"
        "    assert text.startswith(out)\n"
        "    assert len(out.encode('utf-8')) <= max_bytes\n"
        "if __name__ == '__main__':\n"
        "    atheris.Setup(sys.argv, TestOneInput)\n"
        "    atheris.Fuzz()\n",
        encoding="utf-8",
    )
    task = dataclasses.replace(load_task(task_dir), fuzz_runs=500, fuzz_max_seconds=10.0)
    res = FuzzGate().run(GateContext(task=task, workspace=ws, runner=DockerRunner(ws)))

    assert res.status is Status.PASS
    assert "500 runs" in res.summary
    assert not (ws / ".harness").exists()


@pytest.mark.docker
def test_fuzz_hidden_source_marker_never_leaks(tmp_path: Path) -> None:
    task_dir, ws = _setup_workspace(tmp_path, overlay="planted")
    marker = "UNIQUE_HIDDEN_FUZZ_MARKER_918273"
    fuzz_dir = task_dir / "hidden" / "fuzz"
    for f in fuzz_dir.glob("*.py"):
        f.unlink()
    (fuzz_dir / "fuzz_marker.py").write_text(
        "import sys\n"
        "import atheris\n"
        "def TestOneInput(data: bytes) -> None:\n"
        f"    assert False  # {marker}\n"
        "if __name__ == '__main__':\n"
        "    atheris.Setup(sys.argv, TestOneInput)\n"
        "    atheris.Fuzz()\n",
        encoding="utf-8",
    )
    task = dataclasses.replace(load_task(task_dir), fuzz_runs=100, fuzz_max_seconds=10.0)
    res = FuzzGate().run(GateContext(task=task, workspace=ws, runner=DockerRunner(ws)))

    assert res.status is Status.FAIL
    assert marker in res.detail
    assert marker not in res.summary
    assert marker not in res.feedback
    assert res.counterexample is not None
    assert marker not in res.counterexample
    assert not (ws / ".harness").exists()


@pytest.mark.docker
def test_fuzz_syntax_error_target_is_error(tmp_path: Path) -> None:
    task_dir, ws = _setup_workspace(tmp_path, overlay="oracle")
    fuzz_dir = task_dir / "hidden" / "fuzz"
    for f in fuzz_dir.glob("*.py"):
        f.unlink()
    (fuzz_dir / "fuzz_broken.py").write_text("def broken(:\n", encoding="utf-8")

    task = dataclasses.replace(load_task(task_dir), fuzz_runs=100, fuzz_max_seconds=10.0)
    res = FuzzGate().run(GateContext(task=task, workspace=ws, runner=DockerRunner(ws)))

    assert res.status is Status.ERROR
    assert res.feedback == ""
    assert "SyntaxError" in res.detail
    assert not (ws / ".harness").exists()


@pytest.mark.docker
def test_fuzz_import_error_target_vs_code_under_test(tmp_path: Path) -> None:
    # Target imports a nonexistent harness module -> ERROR.
    task_dir1, ws1 = _setup_workspace(tmp_path / "case1", overlay="oracle")
    fuzz_dir1 = task_dir1 / "hidden" / "fuzz"
    for f in fuzz_dir1.glob("*.py"):
        f.unlink()
    (fuzz_dir1 / "fuzz_bad_import.py").write_text(
        "import nonexistent_harness_only_mod_xyz\n", encoding="utf-8"
    )
    task1 = dataclasses.replace(load_task(task_dir1), fuzz_runs=100, fuzz_max_seconds=10.0)
    err_res = FuzzGate().run(GateContext(task=task1, workspace=ws1, runner=DockerRunner(ws1)))
    assert err_res.status is Status.ERROR
    assert not (ws1 / ".harness").exists()

    # Code under test breaks its own import -> FAIL.
    task_dir2, ws2 = _setup_workspace(tmp_path / "case2", overlay="oracle")
    (ws2 / "src" / "truncate_pkg" / "truncate.py").write_text(
        "import missing_submission_dependency\n", encoding="utf-8"
    )
    task2 = dataclasses.replace(load_task(task_dir2), fuzz_runs=100, fuzz_max_seconds=10.0)
    fail_res = FuzzGate().run(GateContext(task=task2, workspace=ws2, runner=DockerRunner(ws2)))
    assert fail_res.status is Status.FAIL
    assert "ModuleNotFoundError" in fail_res.feedback
    assert not (ws2 / ".harness").exists()

    # Code under test raises inside stdlib during module import -> FAIL.
    task_dir3, ws3 = _setup_workspace(tmp_path / "case3", overlay="oracle")
    (ws3 / "src" / "truncate_pkg" / "truncate.py").write_text(
        'import json\n_BAD = json.loads("{bad")\n', encoding="utf-8"
    )
    task3 = dataclasses.replace(load_task(task_dir3), fuzz_runs=100, fuzz_max_seconds=10.0)
    stdlib_fail_res = FuzzGate().run(
        GateContext(task=task3, workspace=ws3, runner=DockerRunner(ws3))
    )
    assert stdlib_fail_res.status is Status.FAIL
    assert "JSONDecodeError" in stdlib_fail_res.feedback
    assert not (ws3 / ".harness").exists()


@pytest.mark.docker
def test_fuzz_infinite_loop_gives_fail_via_timeout_artifact(tmp_path: Path) -> None:
    """An infinite-loop target triggers libFuzzer -timeout=5 and returns FAIL via timeout-*."""
    task_dir, ws = _setup_workspace(tmp_path, overlay="oracle")
    fuzz_dir = task_dir / "hidden" / "fuzz"
    for f in fuzz_dir.glob("*.py"):
        f.unlink()
    (fuzz_dir / "fuzz_hang.py").write_text(
        "import sys\n"
        "import atheris\n"
        "def TestOneInput(data: bytes) -> None:\n"
        "    while True:\n"
        "        pass\n"
        "if __name__ == '__main__':\n"
        "    atheris.Setup(sys.argv, TestOneInput)\n"
        "    atheris.Fuzz()\n",
        encoding="utf-8",
    )
    task = dataclasses.replace(load_task(task_dir), fuzz_runs=100, fuzz_max_seconds=10.0)
    start = time.monotonic()
    res = FuzzGate().run(GateContext(task=task, workspace=ws, runner=DockerRunner(ws)))
    elapsed = time.monotonic() - start

    assert elapsed < task.fuzz_max_seconds + 40.0
    assert res.status is Status.FAIL
    assert "timeout" in res.summary
    assert res.counterexample is not None
    assert res.counterexample.startswith(("b'", 'b"'))
    assert not (ws / ".harness").exists()


@pytest.mark.docker
def test_fuzz_repeatable_counterexample(tmp_path: Path) -> None:
    task_dir, ws = _setup_workspace(tmp_path, overlay="planted")
    task = load_task(task_dir)
    ctx = GateContext(task=task, workspace=ws, runner=DockerRunner(ws))

    res1 = FuzzGate().run(ctx)
    res2 = FuzzGate().run(ctx)

    assert res1.status is Status.FAIL
    assert res2.status is Status.FAIL
    assert res1.counterexample is not None
    assert res1.counterexample == res2.counterexample
    assert not (ws / ".harness").exists()
