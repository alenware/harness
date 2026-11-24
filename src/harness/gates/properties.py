"""Gate running hidden Hypothesis property suites with a fixed deterministic profile.

Profile choice: ``PropertiesGate`` registers and loads a Hypothesis profile with
``max_examples=task.property_examples``, ``derandomize=True``, ``database=None``,
``deadline=None``, and ``print_blob=False``. With ``derandomize=True``, Hypothesis
derives its PRNG seed deterministically from each test function name, so repeated
runs produce identical counterexamples without passing ``--hypothesis-seed``.
``task.property_seed`` is passed via ``--hypothesis-seed`` only when
``derandomize`` is explicitly disabled (``derandomize=False``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from harness.contracts import GateContext, GateResult, Status
from harness.workspace import hidden_copy

HIDDEN_PROPERTIES_NAME = "hidden_properties"
HIDDEN_PROPERTIES_REL = f".harness/{HIDDEN_PROPERTIES_NAME}"
MAX_COUNTEREXAMPLE_CHARS = 1_000
MAX_FEEDBACK_CHARS = 2_000

FIX_GUIDANCE = (
    "Make the implementation handle this input and similar cases generally; "
    "do not special-case the counterexample."
)

_FAILURES_HEADER_RE = re.compile(r"^={3,}\s*FAILURES\s*={3,}$")
_SUMMARY_HEADER_RE = re.compile(r"^={3,}\s*short test summary info\s*={3,}$")
_TOP_SECTION_RE = re.compile(r"^={3,}\s*.+?\s*={3,}$")
_TEST_HEADER_RE = re.compile(r"^_{3,}\s+.+?\s+_{3,}$")
_CAPTURED_SECTION_RE = re.compile(r"^-{3,}\s*Captured\s+.+?-{3,}$")
_PASSED_COUNT_RE = re.compile(r"\b(\d+)\s+passed\b")
_FAILED_COUNT_RE = re.compile(r"\b(\d+)\s+failed\b")
_PYTEST_E_PREFIX_RE = re.compile(r"^E(?: {1,3}|\t)?(.*)$")
_GROUP_PIPE_RE = re.compile(r"^\s*\|\s?(.*)$")
_EXAMPLE_HEADER_RE = re.compile(r"^(?:Falsifying example|Failing test case):\s*(.*)$")
_EXC_LINE_RE = re.compile(r"^([A-Z][A-Za-z0-9_.]*)(?::\s*(.*))?$")
_SUB_EXC_LINE_RE = re.compile(r"^\s*\|+\s*([A-Z][A-Za-z0-9_.]*)(?::\s*(.*))?$")
_SECTION_BREAK_RE = re.compile(r"^(?:={3,}|_{3,}|-{3,}|FAILED\s+|Traceback\b)")

_NON_EXC_PREFIXES = (
    "Falsifying example:",
    "Failing test case:",
    "Explanation:",
    "You can reproduce",
    "During handling",
    "The above exception",
)


@dataclass(frozen=True, slots=True)
class ParsedHypothesisFailure:
    """Sanitized failure data extracted from pytest + Hypothesis output."""

    counterexample: str | None
    assertion_line: str | None


def _combine_output(stdout: str, stderr: str) -> str:
    if stdout and stderr:
        return f"{stdout}\n--- stderr ---\n{stderr}"
    return stdout or stderr


def _cap_chars(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 3] + "..."


def _strip_hidden_path(text: str) -> str:
    return text.replace(f"{HIDDEN_PROPERTIES_REL}/", "").replace(
        f".harness\\{HIDDEN_PROPERTIES_NAME}\\", ""
    )


def _strip_pytest_e_prefix(line: str) -> tuple[bool, str]:
    """Return ``(had_e_prefix, stripped_line)`` preserving inner indentation."""
    if line == "E":
        return True, ""
    if line.startswith("E   "):
        return True, line[4:]
    match = _PYTEST_E_PREFIX_RE.match(line)
    if match is not None and (line.startswith(("E ", "E\t"))):
        return True, match.group(1)
    return False, line


def _is_balanced_call(text: str) -> bool:
    return "(" in text and text.count("(") <= text.count(")")


def _strip_group_pipe(line: str) -> str:
    match = _GROUP_PIPE_RE.match(line)
    return match.group(1) if match is not None else line


def _extract_counterexample(lines: list[str]) -> str | None:
    """Extract the first Hypothesis counterexample call block from failure report lines."""
    for idx, raw_line in enumerate(lines):
        had_e, stripped = _strip_pytest_e_prefix(raw_line)
        if not had_e:
            continue
        in_group = _GROUP_PIPE_RE.match(stripped) is not None
        candidate = _strip_group_pipe(stripped) if in_group else stripped
        header_match = _EXAMPLE_HEADER_RE.match(candidate)
        if header_match is None:
            continue

        rest = header_match.group(1)
        block: list[str] = [candidate]
        if rest and _is_balanced_call(rest):
            return _cap_chars(_strip_hidden_path("\n".join(block)), MAX_COUNTEREXAMPLE_CHARS)

        seen_call_open = "(" in rest
        for next_raw in lines[idx + 1 :]:
            next_had_e, next_line = _strip_pytest_e_prefix(next_raw)
            if not next_had_e:
                break
            if in_group:
                if _GROUP_PIPE_RE.match(next_line) is None:
                    break
                next_line = _strip_group_pipe(next_line)
            if not next_line.strip():
                if seen_call_open:
                    break
                continue
            if _SECTION_BREAK_RE.match(next_line.strip()):
                break
            if next_line.startswith(_NON_EXC_PREFIXES):
                break
            if next_line.startswith((" ", "\t")):
                block.append(next_line)
                if "(" in next_line:
                    seen_call_open = True
                continue
            if not seen_call_open and "(" in next_line:
                block.append(next_line)
                seen_call_open = True
                if _is_balanced_call(next_line):
                    break
                continue
            if next_line.startswith(")"):
                block.append(next_line)
                break
            break

        return _cap_chars(_strip_hidden_path("\n".join(block)), MAX_COUNTEREXAMPLE_CHARS)
    return None


def _extract_assertion_line(lines: list[str]) -> str | None:
    """Extract only the exception/assertion message line, never traceback source."""
    group_line: str | None = None
    for raw_line in lines:
        had_e, stripped = _strip_pytest_e_prefix(raw_line)
        if not had_e or not stripped:
            continue

        sub_match = _SUB_EXC_LINE_RE.match(stripped)
        if sub_match is not None:
            exc_name = sub_match.group(1)
            exc_msg = sub_match.group(2)
            if not (
                exc_msg is None
                and not exc_name.endswith(
                    ("Error", "Exception", "Warning", "Exit", "Interrupt", "StopIteration")
                )
            ):
                candidate = f"{exc_name}: {exc_msg}" if exc_msg is not None else exc_name
                if not candidate.startswith(_NON_EXC_PREFIXES):
                    return _strip_hidden_path(candidate.strip())
            continue

        if stripped.startswith((" ", "\t", "+", "-", "?", "assert ", "where ")):
            continue
        if stripped.startswith(_NON_EXC_PREFIXES):
            continue

        exc_match = _EXC_LINE_RE.match(stripped)
        if exc_match is None:
            continue
        exc_name = exc_match.group(1)
        exc_msg = exc_match.group(2)
        if exc_msg is None and not exc_name.endswith(
            ("Error", "Exception", "Warning", "Exit", "Interrupt", "StopIteration")
        ):
            continue
        candidate = f"{exc_name}: {exc_msg}" if exc_msg is not None else exc_name
        candidate = _strip_hidden_path(candidate.strip())
        if exc_name in ("ExceptionGroup", "BaseExceptionGroup"):
            if group_line is None:
                group_line = candidate
            continue
        return candidate

    return group_line


def _extract_failure_report_lines(output: str) -> list[str]:
    """Return only pytest failure-report lines, excluding captured-output sections."""
    all_lines = output.splitlines()
    start_idx = 0
    for idx, line in enumerate(all_lines):
        if _FAILURES_HEADER_RE.match(line.rstrip()):
            start_idx = idx + 1
            break

    report_lines: list[str] = []
    in_captured = False
    for line in all_lines[start_idx:]:
        rstripped = line.rstrip()
        if _SUMMARY_HEADER_RE.match(rstripped) or _TOP_SECTION_RE.match(rstripped):
            break
        if _TEST_HEADER_RE.match(rstripped):
            in_captured = False
            report_lines.append(line)
            continue
        if _CAPTURED_SECTION_RE.match(rstripped):
            in_captured = True
            continue
        if not in_captured:
            report_lines.append(line)
    return report_lines


def parse_hypothesis_output(output: str) -> ParsedHypothesisFailure:
    """Parse pytest + Hypothesis failure output into sanitized counterexample and message."""
    body_lines = _extract_failure_report_lines(output)

    return ParsedHypothesisFailure(
        counterexample=_extract_counterexample(body_lines),
        assertion_line=_extract_assertion_line(body_lines),
    )


def _write_profile_conftest(
    props_dir: Path,
    *,
    max_examples: int,
    derandomize: bool,
) -> None:
    snippet = (
        "\n# Generated by harness PropertiesGate\n"
        "from hypothesis import settings as _harness_hypothesis_settings\n"
        "_harness_hypothesis_settings.register_profile(\n"
        "    'harness',\n"
        f"    max_examples={max_examples},\n"
        f"    derandomize={derandomize!r},\n"
        "    database=None,\n"
        "    deadline=None,\n"
        "    print_blob=False,\n"
        ")\n"
        "_harness_hypothesis_settings.load_profile('harness')\n"
    )
    conftest_path = props_dir / "conftest.py"
    if conftest_path.exists():
        existing = conftest_path.read_text(encoding="utf-8")
        conftest_path.write_text(existing + snippet, encoding="utf-8")
    else:
        conftest_path.write_text(snippet.lstrip("\n"), encoding="utf-8")


class PropertiesGate:
    """Run ``task.hidden_dir / 'properties'`` via pytest with a fixed Hypothesis profile."""

    name: str = "properties"

    def __init__(self, timeout_s: float = 60.0, *, derandomize: bool = True) -> None:
        self._timeout_s = timeout_s
        self._derandomize = derandomize

    def run(self, ctx: GateContext) -> GateResult:
        hidden_props_dir = ctx.task.hidden_dir / "properties"
        if not hidden_props_dir.is_dir():
            return GateResult(
                gate=self.name,
                status=Status.ERROR,
                summary=f"missing hidden properties directory: {hidden_props_dir}",
            )

        argv = [
            "python",
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            "--tb=short",
            "-rf",
            HIDDEN_PROPERTIES_REL,
        ]
        if not self._derandomize:
            argv.append(f"--hypothesis-seed={ctx.task.property_seed}")

        with hidden_copy(hidden_props_dir, ctx.workspace, HIDDEN_PROPERTIES_NAME) as props_dir:
            _write_profile_conftest(
                props_dir,
                max_examples=ctx.task.property_examples,
                derandomize=self._derandomize,
            )
            res = ctx.runner.run(argv, timeout_s=self._timeout_s)

        detail = _combine_output(res.stdout, res.stderr)

        if res.timed_out:
            return GateResult(
                gate=self.name,
                status=Status.ERROR,
                summary=f"property tests timed out after {self._timeout_s:g}s",
                detail=detail,
            )

        if res.exit_code == 0:
            match = _PASSED_COUNT_RE.search(res.stdout)
            summary = (
                f"{match.group(1)} property test(s) passed" if match else "property tests passed"
            )
            return GateResult(
                gate=self.name,
                status=Status.PASS,
                summary=summary,
                detail=detail,
            )

        if res.exit_code == 1:
            parsed = parse_hypothesis_output(res.stdout)
            failed_match = _FAILED_COUNT_RE.search(res.stdout)
            summary = (
                f"{failed_match.group(1)} property test(s) failed"
                if failed_match
                else "property tests failed"
            )
            if parsed.assertion_line:
                feedback = _cap_chars(
                    f"{parsed.assertion_line}\n{FIX_GUIDANCE}",
                    MAX_FEEDBACK_CHARS,
                )
            else:
                feedback = FIX_GUIDANCE
            return GateResult(
                gate=self.name,
                status=Status.FAIL,
                summary=summary,
                feedback=feedback,
                counterexample=parsed.counterexample,
                detail=detail,
            )

        if res.exit_code == 5:
            return GateResult(
                gate=self.name,
                status=Status.ERROR,
                summary="no property tests collected (pytest exit 5)",
                detail=detail,
            )

        return GateResult(
            gate=self.name,
            status=Status.ERROR,
            summary=f"pytest exited with code {res.exit_code}",
            detail=detail,
        )
