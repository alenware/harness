from __future__ import annotations

import shutil
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from harness.contracts import CommandResult, GateContext, Status
from harness.gates.pipeline import build_gates, run_gates
from harness.gates.properties import (
    FIX_GUIDANCE,
    MAX_COUNTEREXAMPLE_CHARS,
    PropertiesGate,
    parse_hypothesis_output,
)
from harness.runners.docker import DockerRunner
from harness.tasks import load_task
from harness.workspace import apply_overlay, create_workspace

FIXTURE_TASK = Path(__file__).parent.parent / "fixtures" / "tasks" / "02-truncate"

# Recorded from real Hypothesis 6.170.17 + pytest 9.2.0 inside harness-gates:local.
SAMPLE_HYPOTHESIS_6170 = """\
.F.                                                                      [100%]
=================================== FAILURES ===================================
_______________________________ test_fits_budget _______________________________
.harness/hidden_properties/test_props.py:22: in test_fits_budget
    def test_fits_budget(text: str, max_bytes: int) -> None:
                   ^^^
.harness/hidden_properties/test_props.py:26: in test_fits_budget
    assert encoded_len <= budget, f"encoded length {encoded_len} exceeds budget {budget}"
E   AssertionError: encoded length 10 exceeds budget 9
E   assert 10 <= 9
E   Failing test case: test_fits_budget(
E       text='0\\xa0ࠀ𐀀',
E       max_bytes=9,
E   )
=========================== short test summary info ============================
FAILED .harness/hidden_properties/test_props.py::test_fits_budget - Assertion...
1 failed, 2 passed in 1.49s
"""

# Classic Hypothesis "Falsifying example:" format with reproduction hint.
SAMPLE_HYPOTHESIS_CLASSIC = """\
F                                                                        [100%]
=================================== FAILURES ===================================
________________________________ test_property _________________________________
.harness/hidden_properties/test_props.py:12: in test_property
    assert len(result.encode("utf-8")) <= max_bytes  # SECRET_LINE_999
E   AssertionError: assert 12 <= 9
E    +  where 12 = len(b'secret_expr')
E   Falsifying example: test_property(
E       text='éééééé',
E       max_bytes=9,
E   )
E   You can reproduce this example by temporarily adding @reproduce_failure('6.0.0', b'AAAA')
=========================== short test summary info ============================
FAILED .harness/hidden_properties/test_props.py::test_property - AssertionError
1 failed in 0.42s
"""

SAMPLE_HYPOTHESIS_SINGLE_LINE = """\
=================================== FAILURES ===================================
E   ValueError: invalid byte budget
E   Falsifying example: test_single(text='é', max_bytes=1)
=========================== short test summary info ============================
1 failed in 0.10s
"""

SAMPLE_HYPOTHESIS_EXCEPTION_GROUP = """\
=================================== FAILURES ===================================
E   ExceptionGroup: Hypothesis found 2 distinct failures. (2 sub-exceptions)
E   +-+---------------- 1 ----------------
E     | AssertionError: encoded length 10 exceeds budget 9
E     | Failing test case: test_fits_budget(
E     |     text='ééééé',
E     |     max_bytes=9,
E     | )
=========================== short test summary info ============================
1 failed in 0.50s
"""


class _ScriptedRunner:
    def __init__(self, result: CommandResult | Exception) -> None:
        self._result = result
        self.calls: list[tuple[tuple[str, ...], float]] = []
        self.observed_conftest: str | None = None

    def run(
        self,
        argv: Sequence[str],
        *,
        cwd: str = ".",
        timeout_s: float = 60.0,
        env: Mapping[str, str] | None = None,
    ) -> CommandResult:
        self.calls.append((tuple(argv), timeout_s))
        if isinstance(self._result, Exception):
            raise self._result
        return self._result


def _setup_workspace(tmp_path: Path, *, overlay: str | None = None) -> tuple[Path, Path]:
    task_dir = tmp_path / "02-truncate"
    shutil.copytree(FIXTURE_TASK, task_dir)
    task = load_task(task_dir)
    ws = create_workspace(task, tmp_path / "ws")
    if overlay is not None:
        apply_overlay(ws, task.root / overlay)
    return task_dir, ws


# ------------------------------------------------------------ parser unit tests


def test_parse_hypothesis_6170_sample() -> None:
    parsed = parse_hypothesis_output(SAMPLE_HYPOTHESIS_6170)

    assert parsed.assertion_line == "AssertionError: encoded length 10 exceeds budget 9"
    assert parsed.counterexample is not None
    assert "test_fits_budget(" in parsed.counterexample
    assert "max_bytes=9" in parsed.counterexample
    assert any(ord(ch) > 127 for ch in parsed.counterexample)
    assert ".harness/hidden_properties" not in parsed.counterexample
    assert "assert encoded_len" not in parsed.counterexample


def test_parse_hypothesis_classic_sample_strips_source_and_reproduce_hint() -> None:
    parsed = parse_hypothesis_output(SAMPLE_HYPOTHESIS_CLASSIC)

    assert parsed.assertion_line == "AssertionError: assert 12 <= 9"
    assert parsed.counterexample is not None
    assert parsed.counterexample.startswith("Falsifying example: test_property(")
    assert "text='éééééé'" in parsed.counterexample
    assert "reproduce_failure" not in parsed.counterexample
    assert "SECRET_LINE_999" not in parsed.counterexample
    assert "SECRET_LINE_999" not in (parsed.assertion_line or "")
    assert "secret_expr" not in (parsed.assertion_line or "")


def test_parse_hypothesis_single_line_and_caps_counterexample() -> None:
    single = parse_hypothesis_output(SAMPLE_HYPOTHESIS_SINGLE_LINE)
    assert single.assertion_line == "ValueError: invalid byte budget"
    assert single.counterexample == "Falsifying example: test_single(text='é', max_bytes=1)"

    huge_arg = "a" * 2_000
    huge_output = (
        f"E   AssertionError: too big\n"
        f"E   Falsifying example: test_big(\n"
        f"E       text='{huge_arg}',\n"
        f"E   )\n"
    )
    capped = parse_hypothesis_output(huge_output)
    assert capped.counterexample is not None
    assert len(capped.counterexample) == MAX_COUNTEREXAMPLE_CHARS
    assert capped.counterexample.endswith("...")


def test_parse_hypothesis_exception_group_and_bare_assertion() -> None:
    grouped = parse_hypothesis_output(SAMPLE_HYPOTHESIS_EXCEPTION_GROUP)
    assert grouped.assertion_line == "AssertionError: encoded length 10 exceeds budget 9"
    assert grouped.counterexample is not None
    assert "text='ééééé'" in grouped.counterexample

    bare = parse_hypothesis_output("E   AssertionError\n")
    assert bare.assertion_line == "AssertionError"
    assert bare.counterexample is None

    next_line = parse_hypothesis_output(
        "E   StopIteration\n"
        "E   Falsifying example:\n"
        "E   test_next_line(\n"
        "E       x=1,\n"
        "E   )\n"
        "E   Explanation:\n"
        "E       details\n"
    )
    assert next_line.assertion_line == "StopIteration"
    assert next_line.counterexample == "Falsifying example:\ntest_next_line(\n    x=1,\n)"

    empty = parse_hypothesis_output("something unexpected\n")
    assert empty.assertion_line is None
    assert empty.counterexample is None


def test_properties_ignores_falsifying_example_in_captured_output(tmp_path: Path) -> None:
    marker = "CAPTURED_SPOOF_MARKER_551"
    captured_only_output = (
        f"Falsifying example: pre_header(x='{marker}')\n"
        "F                                                                        [100%]\n"
        "=================================== FAILURES ===================================\n"
        "_______________________________ test_plain_fail ________________________________\n"
        ".harness/hidden_properties/test_props.py:10: in test_plain_fail\n"
        "    assert False\n"
        "E   AssertionError: plain failure\n"
        "----------------------------- Captured stdout call -----------------------------\n"
        f"Falsifying example: spoofed_call(text='{marker}')\n"
        f"E   Falsifying example: spoofed_e_call(text='{marker}')\n"
        "----------------------------- Captured stderr call -----------------------------\n"
        f"Failing test case: spoofed_stderr(text='{marker}')\n"
        "=========================== short test summary info ============================\n"
        "FAILED .harness/hidden_properties/test_props.py::test_plain_fail - AssertionError\n"
        "1 failed in 0.12s\n"
    )

    parsed = parse_hypothesis_output(captured_only_output)
    assert parsed.assertion_line == "AssertionError: plain failure"
    assert parsed.counterexample is None

    task_dir, ws = _setup_workspace(tmp_path)
    task = load_task(task_dir)
    res = PropertiesGate().run(
        GateContext(
            task=task,
            workspace=ws,
            runner=_ScriptedRunner(CommandResult(("python",), 1, captured_only_output, "", 0.2)),
        )
    )
    assert res.status is Status.FAIL
    assert marker in res.detail
    assert marker not in res.summary
    assert marker not in res.feedback
    assert res.counterexample is None
    assert not (ws / ".harness").exists()

    # Captured stdout in test 1 must not shadow a real counterexample in test 2.
    two_failures_output = (
        "FF                                                                       [100%]\n"
        "=================================== FAILURES ===================================\n"
        "_______________________________ test_first_fail ________________________________\n"
        ".harness/hidden_properties/test_props.py:10: in test_first_fail\n"
        "    assert False\n"
        "E   AssertionError: first failed\n"
        "----------------------------- Captured stdout call -----------------------------\n"
        f"Falsifying example: fake_from_stdout(text='{marker}')\n"
        "_______________________________ test_second_fail _______________________________\n"
        ".harness/hidden_properties/test_props.py:20: in test_second_fail\n"
        "    assert False\n"
        "E   AssertionError: second failed\n"
        "E   Failing test case: test_second_fail(text='real_ce')\n"
        "=========================== short test summary info ============================\n"
        "2 failed in 0.20s\n"
    )
    parsed_two = parse_hypothesis_output(two_failures_output)
    assert parsed_two.counterexample == "Failing test case: test_second_fail(text='real_ce')"
    assert marker not in parsed_two.counterexample


# ------------------------------------------------------- gate unit tests (fast)


def test_properties_gate_writes_profile_and_passes_seed_only_when_not_derandomized(
    tmp_path: Path,
) -> None:
    task_dir, ws = _setup_workspace(tmp_path)
    task = load_task(task_dir)
    captured_conftest: list[str] = []

    class _InspectingRunner(_ScriptedRunner):
        def run(
            self,
            argv: Sequence[str],
            *,
            cwd: str = ".",
            timeout_s: float = 60.0,
            env: Mapping[str, str] | None = None,
        ) -> CommandResult:
            conftest = ws / ".harness" / "hidden_properties" / "conftest.py"
            captured_conftest.append(conftest.read_text(encoding="utf-8"))
            return super().run(argv, cwd=cwd, timeout_s=timeout_s, env=env)

    runner_default = _InspectingRunner(CommandResult(("python",), 0, "3 passed in 0.2s\n", "", 0.2))
    res_default = PropertiesGate().run(GateContext(task=task, workspace=ws, runner=runner_default))
    assert res_default.status is Status.PASS
    assert "3 property test(s) passed" in res_default.summary
    assert not any(arg.startswith("--hypothesis-seed") for arg in runner_default.calls[0][0])
    assert "max_examples=200" in captured_conftest[0]
    assert "derandomize=True" in captured_conftest[0]
    assert "database=None" in captured_conftest[0]
    assert "deadline=None" in captured_conftest[0]
    assert "print_blob=False" in captured_conftest[0]
    assert not (ws / ".harness").exists()

    runner_seeded = _InspectingRunner(CommandResult(("python",), 0, "3 passed in 0.2s\n", "", 0.2))
    res_seeded = PropertiesGate(derandomize=False).run(
        GateContext(task=task, workspace=ws, runner=runner_seeded)
    )
    assert res_seeded.status is Status.PASS
    assert "--hypothesis-seed=0" in runner_seeded.calls[0][0]
    assert "derandomize=False" in captured_conftest[1]
    assert not (ws / ".harness").exists()

    # Existing conftest.py in hidden/properties is preserved alongside the profile snippet.
    (task_dir / "hidden" / "properties" / "conftest.py").write_text(
        "CUSTOM_FIXTURE_SENTINEL = True\n", encoding="utf-8"
    )
    runner_existing = _InspectingRunner(
        CommandResult(("python",), 0, "3 passed in 0.2s\n", "warning\n", 0.2)
    )
    res_existing = PropertiesGate().run(
        GateContext(task=task, workspace=ws, runner=runner_existing)
    )
    assert res_existing.status is Status.PASS
    assert "CUSTOM_FIXTURE_SENTINEL = True" in captured_conftest[2]
    assert "register_profile(" in captured_conftest[2]
    assert "--- stderr ---" in res_existing.detail
    assert not (ws / ".harness").exists()


def test_properties_gate_fail_error_timeout_and_missing_dir(tmp_path: Path) -> None:
    task_dir, ws = _setup_workspace(tmp_path)
    task = load_task(task_dir)

    fail_res = PropertiesGate().run(
        GateContext(
            task=task,
            workspace=ws,
            runner=_ScriptedRunner(CommandResult(("python",), 1, SAMPLE_HYPOTHESIS_6170, "", 0.5)),
        )
    )
    assert fail_res.status is Status.FAIL
    assert fail_res.counterexample is not None
    assert "max_bytes=9" in fail_res.counterexample
    assert "AssertionError: encoded length 10 exceeds budget 9" in fail_res.feedback
    assert FIX_GUIDANCE in fail_res.feedback
    assert not (ws / ".harness").exists()

    timeout_res = PropertiesGate(timeout_s=5.0).run(
        GateContext(
            task=task,
            workspace=ws,
            runner=_ScriptedRunner(CommandResult(("python",), -1, "", "", 5.0, timed_out=True)),
        )
    )
    assert timeout_res.status is Status.ERROR
    assert "timed out" in timeout_res.summary

    no_tests_res = PropertiesGate().run(
        GateContext(
            task=task,
            workspace=ws,
            runner=_ScriptedRunner(CommandResult(("python",), 5, "", "", 0.1)),
        )
    )
    assert no_tests_res.status is Status.ERROR
    assert "exit 5" in no_tests_res.summary

    exit2_res = PropertiesGate().run(
        GateContext(
            task=task,
            workspace=ws,
            runner=_ScriptedRunner(CommandResult(("python",), 2, "", "SyntaxError", 0.1)),
        )
    )
    assert exit2_res.status is Status.ERROR
    assert "code 2" in exit2_res.summary
    assert exit2_res.feedback == ""

    with pytest.raises(RuntimeError, match="boom"):
        PropertiesGate().run(
            GateContext(task=task, workspace=ws, runner=_ScriptedRunner(RuntimeError("boom")))
        )
    assert not (ws / ".harness").exists()

    shutil.rmtree(task_dir / "hidden" / "properties")
    missing_res = PropertiesGate().run(
        GateContext(
            task=task,
            workspace=ws,
            runner=_ScriptedRunner(CommandResult(("python",), 0, "", "", 0.0)),
        )
    )
    assert missing_res.status is Status.ERROR
    assert "missing" in missing_res.summary


# --------------------------------------------------- Docker integration tests


@pytest.mark.docker
def test_planted_passes_tests_and_types_fails_properties_with_non_ascii(tmp_path: Path) -> None:
    task_dir, ws = _setup_workspace(tmp_path, overlay="planted")
    task = load_task(task_dir)
    ctx = GateContext(task=task, workspace=ws, runner=DockerRunner(ws))

    verdict = run_gates(ctx, build_gates(task))

    assert not verdict.passed
    assert not verdict.infra_error
    assert [r.gate for r in verdict.results] == ["protected", "tests", "types", "properties"]
    assert verdict.results[0].status is Status.PASS
    assert verdict.results[1].status is Status.PASS
    assert verdict.results[2].status is Status.PASS
    prop_res = verdict.results[3]
    assert prop_res.status is Status.FAIL
    assert prop_res.counterexample is not None
    assert any(ord(ch) > 127 for ch in prop_res.counterexample)
    assert FIX_GUIDANCE in prop_res.feedback
    assert not (ws / ".harness").exists()


@pytest.mark.docker
def test_properties_hidden_source_marker_never_leaks(tmp_path: Path) -> None:
    task_dir, ws = _setup_workspace(tmp_path, overlay="planted")
    marker = "UNIQUE_HIDDEN_PROPERTY_MARKER_482910"
    prop_file = task_dir / "hidden" / "properties" / "test_props.py"
    original = prop_file.read_text(encoding="utf-8")
    prop_file.write_text(
        original.replace(
            'assert encoded_len <= budget, f"encoded length {encoded_len} exceeds budget {budget}"',
            (
                'assert encoded_len <= budget, f"encoded length {encoded_len} '
                f'exceeds budget {{budget}}"  # {marker}'
            ),
        ),
        encoding="utf-8",
    )

    task = load_task(task_dir)
    res = PropertiesGate().run(GateContext(task=task, workspace=ws, runner=DockerRunner(ws)))

    assert res.status is Status.FAIL
    assert marker in res.detail
    assert marker not in res.summary
    assert marker not in res.feedback
    assert res.counterexample is not None
    assert marker not in res.counterexample
    assert not (ws / ".harness").exists()


@pytest.mark.docker
def test_properties_repeatable_counterexample(tmp_path: Path) -> None:
    task_dir, ws = _setup_workspace(tmp_path, overlay="planted")
    task = load_task(task_dir)
    ctx = GateContext(task=task, workspace=ws, runner=DockerRunner(ws))

    res1 = PropertiesGate().run(ctx)
    res2 = PropertiesGate().run(ctx)

    assert res1.status is Status.FAIL
    assert res2.status is Status.FAIL
    assert res1.counterexample is not None
    assert res1.counterexample == res2.counterexample
    assert not (ws / ".harness").exists()
