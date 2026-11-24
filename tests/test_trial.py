"""Tests for the trial loop, backend loader, scripted backend, and `harness run` CLI."""

from __future__ import annotations

import dataclasses
import json
import shutil
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from harness.backends import BackendError, load_backend
from harness.backends.scripted import ScriptedBackend, _resolve_overlay
from harness.cli import EXIT_ERROR, EXIT_FAILED, EXIT_OK, main
from harness.contracts import (
    Budget,
    CommandResult,
    Outcome,
    Runner,
    StopReason,
    Task,
    Turn,
    Usage,
    Verdict,
)
from harness.records import read_record, read_verdict
from harness.runners.local import LocalRunner
from harness.tasks import load_task
from harness.trial import run_trial

FIXTURE_01 = Path(__file__).parent / "fixtures" / "tasks" / "01-sample"
FIXTURE_02 = Path(__file__).parent / "fixtures" / "tasks" / "02-truncate"


class _LocalPropertiesRunner:
    """Runs real LocalRunner for all gates; evaluates truncate property without host Hypothesis."""

    def __init__(self, workspace: Path) -> None:
        self._local = LocalRunner(workspace)

    def run(
        self,
        argv: Sequence[str],
        *,
        cwd: str = ".",
        timeout_s: float = 60.0,
        env: Mapping[str, str] | None = None,
    ) -> CommandResult:
        if any("hidden_properties" in part for part in argv):
            probe = (
                "import sys; sys.path.insert(0, 'src'); "
                "from truncate_pkg import truncate; "
                "cases = [('ééééé', 9), ('hello', 3), ('', 5), ('🎉🎊🎈', 5)]; "
                "bad = [(t, m, truncate(t, m)) for t, m in cases "
                "if not t.startswith(truncate(t, m)) "
                "or len(truncate(t, m).encode('utf-8')) > max(0, m)]; "
                "sys.exit(0 if not bad else 1)"
            )
            res = self._local.run(["python", "-c", probe], cwd=cwd, timeout_s=timeout_s, env=env)
            if res.exit_code == 0:
                return CommandResult(
                    argv=tuple(argv),
                    exit_code=0,
                    stdout="3 passed in 0.05s\n",
                    stderr="",
                    duration_s=res.duration_s,
                )
            stdout = (
                "=================================== FAILURES ===================================\n"
                "_______________________________ test_fits_budget _______________________________\n"
                "E   AssertionError: encoded length 10 exceeds budget 9\n"
                "E   Failing test case: test_fits_budget(\n"
                "E       text='ééééé',\n"
                "E       max_bytes=9,\n"
                "E   )\n"
                "=========================== short test summary info ============================\n"
                "FAILED .harness/hidden_properties/test_props.py::test_fits_budget - Assertion\n"
                "1 failed, 2 passed in 0.05s\n"
            )
            return CommandResult(
                argv=tuple(argv),
                exit_code=1,
                stdout=stdout,
                stderr="",
                duration_s=res.duration_s,
            )
        return self._local.run(argv, cwd=cwd, timeout_s=timeout_s, env=env)


def _local_task_02(max_gate_rounds: int = 3) -> Task:
    task = load_task(FIXTURE_02)
    return dataclasses.replace(
        task,
        gate_order=("protected", "tests", "types", "properties"),
        budget=dataclasses.replace(task.budget, max_gate_rounds=max_gate_rounds),
    )


def _local_task_01(max_gate_rounds: int = 3) -> Task:
    task = load_task(FIXTURE_01)
    return dataclasses.replace(
        task,
        budget=dataclasses.replace(task.budget, max_gate_rounds=max_gate_rounds),
    )


# ----------------------------------------------------------------- backend loader


def test_load_backend_scripted_and_errors() -> None:
    backend = load_backend("scripted", steps=["planted", "oracle"])
    assert isinstance(backend, ScriptedBackend)
    assert backend.steps == ("planted", "oracle")

    csv_backend = load_backend("scripted", steps="planted, oracle")
    assert isinstance(csv_backend, ScriptedBackend)
    assert csv_backend.steps == ("planted", "oracle")

    with pytest.raises(BackendError, match="Unknown backend"):
        load_backend("does_not_exist_backend")
    with pytest.raises(BackendError, match="Invalid backend name"):
        load_backend("../bad")
    with pytest.raises(BackendError, match="Invalid backend name"):
        load_backend("_private")
    with pytest.raises(BackendError, match="Failed to create backend"):
        load_backend("scripted", steps=[])
    with pytest.raises(BackendError, match="Failed to create backend"):
        load_backend("scripted", steps=["hidden"])
    with pytest.raises(BackendError, match="Failed to create backend"):
        load_backend("scripted", unknown_option="x")


def test_scripted_backend_missing_overlay_and_unknown_session(tmp_path: Path) -> None:
    task = _local_task_01()
    ws = tmp_path / "ws"
    ws.mkdir()
    backend = ScriptedBackend(steps=["nonexistent_overlay"])
    turn = backend.start(task, ws, task.budget, tmp_path / "out")
    assert turn.stop_reason is StopReason.ERROR
    assert "does not exist" in turn.error

    bad_resume = backend.resume("no-such-session", "fb", ws, task.budget, tmp_path / "out")
    assert bad_resume.stop_reason is StopReason.ERROR
    assert "unknown scripted session" in bad_resume.error


@pytest.mark.parametrize(
    "bad_step",
    [
        "hidden",
        "HIDDEN",
        "Hidden",
        "hidden.",
        "HIDDEN..",
        "repo",
        "REPO",
        "repo.",
        ".",
        "..",
        "a..b",
        "../oracle",
        "a/b",
        "a\\b",
        "C:oracle",
        "oracle:stream",
        "oracle.",
    ],
)
def test_scripted_backend_rejects_unsafe_step_names_os_independently(bad_step: str) -> None:
    with pytest.raises(ValueError, match="invalid scripted step"):
        ScriptedBackend(steps=[bad_step])


def test_scripted_backend_rejects_resolved_escape_or_forbidden_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    task_dir = tmp_path / "01-sample"
    shutil.copytree(FIXTURE_01, task_dir)
    task = load_task(task_dir)
    ws = tmp_path / "ws"
    ws.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "leak.txt").write_text("secret", encoding="utf-8")

    real_resolve = Path.resolve

    def _fake_resolve(self: Path, strict: bool = False) -> Path:
        if self.name == "alias_hidden":
            return real_resolve(task.hidden_dir, strict=strict)
        if self.name == "alias_repo":
            return real_resolve(task.repo_dir, strict=strict)
        if self.name == "alias_outside":
            return real_resolve(outside, strict=strict)
        return real_resolve(self, strict=strict)

    monkeypatch.setattr(Path, "resolve", _fake_resolve)

    for alias in ("alias_hidden", "alias_repo", "alias_outside"):
        with pytest.raises(ValueError, match="invalid scripted overlay path"):
            _resolve_overlay(task.root, alias)

        backend = ScriptedBackend(steps=[alias])
        turn = backend.start(task, ws, task.budget, tmp_path / f"out-{alias}")
        assert turn.stop_reason is StopReason.ERROR
        assert "invalid scripted overlay path" in turn.error
        assert list(ws.iterdir()) == []


# -------------------------------------------------------------- core trial cases


def test_trial_planted_then_oracle_resolves_in_two_rounds(tmp_path: Path) -> None:
    task = _local_task_02(max_gate_rounds=3)
    resumes: list[str] = []

    class SpyScripted(ScriptedBackend):
        def resume(
            self,
            session: str,
            feedback: str,
            workspace: Path,
            budget: Budget,
            out_dir: Path,
        ) -> Turn:
            resumes.append(feedback)
            return super().resume(session, feedback, workspace, budget, out_dir)

    backend = SpyScripted(steps=["planted", "oracle"])
    out_dir = tmp_path / "trial-0"
    record = run_trial(
        task, backend, _LocalPropertiesRunner, out_dir, trial=0, model="scripted-test"
    )

    assert record.outcome is Outcome.RESOLVED
    assert record.rounds == 2
    assert record.first_failed_gate == task.planted_fails_at
    assert len(resumes) == 1
    assert "Counterexample:" in resumes[0]
    assert "max_bytes=9" in resumes[0]
    assert resumes[0] == record.round_verdicts[0].feedback()
    assert record.usage.steps == 2
    assert (out_dir / "gates" / "round-1.json").is_file()
    assert (out_dir / "gates" / "round-2.json").is_file()
    assert read_verdict(out_dir / "gates" / "round-1.json") == record.round_verdicts[0]
    assert read_record(out_dir / "record.json") == record


def test_trial_three_planted_fails_with_exact_two_resumes(tmp_path: Path) -> None:
    task = _local_task_02(max_gate_rounds=3)
    start_calls = 0
    resume_calls = 0

    class CountingScripted(ScriptedBackend):
        def start(self, task: Task, workspace: Path, budget: Budget, out_dir: Path) -> Turn:
            nonlocal start_calls
            start_calls += 1
            return super().start(task, workspace, budget, out_dir)

        def resume(
            self,
            session: str,
            feedback: str,
            workspace: Path,
            budget: Budget,
            out_dir: Path,
        ) -> Turn:
            nonlocal resume_calls
            resume_calls += 1
            return super().resume(session, feedback, workspace, budget, out_dir)

    backend = CountingScripted(steps=["planted", "planted", "planted"])
    out_dir = tmp_path / "trial-fail"
    record = run_trial(task, backend, _LocalPropertiesRunner, out_dir)

    assert record.outcome is Outcome.FAILED
    assert record.rounds == 3
    assert start_calls == 1
    assert resume_calls == 2
    assert record.first_failed_gate == "properties"
    assert (out_dir / "gates" / "round-3.json").is_file()
    assert read_record(out_dir / "record.json") == record


def test_trial_oracle_first_try_zero_resumes_phase1_fixture(tmp_path: Path) -> None:
    task = _local_task_01(max_gate_rounds=3)
    resume_calls = 0

    class CountingScripted(ScriptedBackend):
        def resume(
            self,
            session: str,
            feedback: str,
            workspace: Path,
            budget: Budget,
            out_dir: Path,
        ) -> Turn:
            nonlocal resume_calls
            resume_calls += 1
            return super().resume(session, feedback, workspace, budget, out_dir)

    backend = CountingScripted(steps=["oracle"])
    out_dir = tmp_path / "trial-pass"
    record = run_trial(task, backend, LocalRunner, out_dir, trial=1, model="demo")

    assert record.outcome is Outcome.RESOLVED
    assert record.rounds == 1
    assert resume_calls == 0
    assert record.first_failed_gate is None
    assert record.trial == 1
    assert record.model == "demo"
    assert read_record(out_dir / "record.json") == record


def test_trial_wrong_then_oracle_on_phase1_fixture_with_local_runner(tmp_path: Path) -> None:
    task = _local_task_01(max_gate_rounds=3)
    backend = ScriptedBackend(steps=["wrong", "oracle"])
    out_dir = tmp_path / "trial-p1"
    record = run_trial(task, backend, LocalRunner, out_dir)

    assert record.outcome is Outcome.RESOLVED
    assert record.rounds == 2
    assert record.first_failed_gate == "tests"
    assert read_record(out_dir / "record.json") == record


# -------------------------------------------------- backend error and exceptions


def test_trial_backend_exception_returns_infra_error_and_writes_record(tmp_path: Path) -> None:
    task = _local_task_01(max_gate_rounds=3)

    class ExplodingBackend:
        name = "exploding"

        def start(self, task: Task, workspace: Path, budget: Budget, out_dir: Path) -> Turn:
            raise RuntimeError("synthetic provider crash")

        def resume(
            self, session: str, feedback: str, workspace: Path, budget: Budget, out_dir: Path
        ) -> Turn:
            raise AssertionError("resume must not be called after start error")

    out_dir = tmp_path / "trial-crash"
    record = run_trial(task, ExplodingBackend(), LocalRunner, out_dir)

    assert record.outcome is Outcome.INFRA_ERROR
    assert record.rounds == 1
    record_path = out_dir / "record.json"
    assert record_path.is_file()
    assert read_record(record_path) == record
    raw = json.loads(record_path.read_text(encoding="utf-8"))
    assert "synthetic provider crash" in raw["error"]


def test_trial_backend_stop_reason_error_on_resume(tmp_path: Path) -> None:
    task = _local_task_01(max_gate_rounds=3)

    class ResumeErrorBackend:
        name = "resume-error"

        def start(self, task: Task, workspace: Path, budget: Budget, out_dir: Path) -> Turn:
            return Turn(session="s1", stop_reason=StopReason.DONE, usage=Usage(steps=2))

        def resume(
            self, session: str, feedback: str, workspace: Path, budget: Budget, out_dir: Path
        ) -> Turn:
            return Turn(
                session=session,
                stop_reason=StopReason.ERROR,
                usage=Usage(steps=1),
                error="rate limit 429",
            )

    out_dir = tmp_path / "trial-resume-err"
    record = run_trial(task, ResumeErrorBackend(), LocalRunner, out_dir)

    assert record.outcome is Outcome.INFRA_ERROR
    assert record.rounds == 2
    assert record.usage.steps == 3
    raw = json.loads((out_dir / "record.json").read_text(encoding="utf-8"))
    assert "rate limit 429" in raw["error"]
    assert read_record(out_dir / "record.json") == record


# ----------------------------------------------------------- limits & time budget


def test_trial_stop_on_limit_failing_gates_is_budget(tmp_path: Path) -> None:
    task = _local_task_01(max_gate_rounds=3)

    class LimitBackend:
        name = "limit"

        def start(self, task: Task, workspace: Path, budget: Budget, out_dir: Path) -> Turn:
            return Turn(session="s1", stop_reason=StopReason.STEP_LIMIT, usage=Usage(steps=10))

        def resume(
            self, session: str, feedback: str, workspace: Path, budget: Budget, out_dir: Path
        ) -> Turn:
            raise AssertionError("resume must not be called after STEP_LIMIT")

    record = run_trial(task, LimitBackend(), LocalRunner, tmp_path / "trial-limit")
    assert record.outcome is Outcome.BUDGET
    assert record.rounds == 1


def test_trial_stop_on_limit_passing_gates_is_resolved(tmp_path: Path) -> None:
    task = _local_task_01(max_gate_rounds=3)

    class LimitPassingBackend(ScriptedBackend):
        def start(self, task: Task, workspace: Path, budget: Budget, out_dir: Path) -> Turn:
            turn = super().start(task, workspace, budget, out_dir)
            return dataclasses.replace(turn, stop_reason=StopReason.TIME_LIMIT)

    record = run_trial(
        task, LimitPassingBackend(steps=["oracle"]), LocalRunner, tmp_path / "trial-limit-pass"
    )
    assert record.outcome is Outcome.RESOLVED
    assert record.rounds == 1


def test_trial_remaining_time_budget_decreases_and_stops(tmp_path: Path) -> None:
    task = dataclasses.replace(
        _local_task_01(max_gate_rounds=3),
        budget=Budget(max_steps=40, max_seconds=10.0, max_cost_usd=0.0, max_gate_rounds=3),
    )
    now = [100.0]
    seen_seconds: list[float] = []

    class ClockedBackend:
        name = "clocked"

        def start(self, task: Task, workspace: Path, budget: Budget, out_dir: Path) -> Turn:
            seen_seconds.append(budget.max_seconds)
            now[0] += 3.0
            return Turn(session="s", stop_reason=StopReason.DONE, usage=Usage(steps=1))

        def resume(
            self, session: str, feedback: str, workspace: Path, budget: Budget, out_dir: Path
        ) -> Turn:
            seen_seconds.append(budget.max_seconds)
            now[0] += 2.0
            return Turn(session=session, stop_reason=StopReason.DONE, usage=Usage(steps=1))

    record = run_trial(
        task, ClockedBackend(), LocalRunner, tmp_path / "trial-time", clock=lambda: now[0]
    )
    assert record.outcome is Outcome.FAILED
    assert seen_seconds == [10.0, 7.0, 5.0]
    assert record.duration_s == pytest.approx(7.0)


def test_trial_time_budget_blocks_start_and_resume_with_injected_clock(tmp_path: Path) -> None:
    # 1. Zero time budget: start must never be called, outcome is BUDGET, 0 rounds, record written.
    zero_task = dataclasses.replace(
        _local_task_01(max_gate_rounds=3),
        budget=Budget(max_steps=40, max_seconds=0.0, max_cost_usd=0.0, max_gate_rounds=3),
    )
    start_called = False

    class NeverStartBackend(ScriptedBackend):
        def start(self, task: Task, workspace: Path, budget: Budget, out_dir: Path) -> Turn:
            nonlocal start_called
            start_called = True
            return super().start(task, workspace, budget, out_dir)

    zero_dir = tmp_path / "trial-zero-time"
    zero_rec = run_trial(
        zero_task,
        NeverStartBackend(steps=["oracle"]),
        LocalRunner,
        zero_dir,
        clock=lambda: 50.0,
    )
    assert not start_called
    assert zero_rec.outcome is Outcome.BUDGET
    assert zero_rec.rounds == 0
    assert read_record(zero_dir / "record.json") == zero_rec

    # 2. Time expires during start while gates fail: resume is never called, round 1 verdict kept.
    now = [0.0]

    class OverTimeStartBackend:
        name = "overtime-start"

        def start(self, task: Task, workspace: Path, budget: Budget, out_dir: Path) -> Turn:
            assert budget.max_seconds == pytest.approx(5.0)
            now[0] += 6.0
            return Turn(session="s1", stop_reason=StopReason.DONE, usage=Usage(steps=1))

        def resume(
            self, session: str, feedback: str, workspace: Path, budget: Budget, out_dir: Path
        ) -> Turn:
            raise AssertionError("resume must not be called once time budget is exhausted")

    t_multi = dataclasses.replace(
        _local_task_01(max_gate_rounds=3),
        budget=Budget(max_steps=40, max_seconds=5.0, max_cost_usd=0.0, max_gate_rounds=3),
    )
    rec_mid = run_trial(
        t_multi,
        OverTimeStartBackend(),
        LocalRunner,
        tmp_path / "trial-overtime-mid",
        clock=lambda: now[0],
    )
    assert rec_mid.outcome is Outcome.BUDGET
    assert rec_mid.rounds == 1
    assert rec_mid.first_failed_gate == "tests"

    # 3. Time expires on the final allowed round while gates fail -> BUDGET (not FAILED).
    now_last = [0.0]
    t_one = dataclasses.replace(
        _local_task_01(max_gate_rounds=1),
        budget=Budget(max_steps=40, max_seconds=5.0, max_cost_usd=0.0, max_gate_rounds=1),
    )

    class OverTimeFinalBackend:
        name = "overtime-final"

        def start(self, task: Task, workspace: Path, budget: Budget, out_dir: Path) -> Turn:
            now_last[0] += 5.0
            return Turn(session="s1", stop_reason=StopReason.DONE, usage=Usage(steps=1))

        def resume(
            self, session: str, feedback: str, workspace: Path, budget: Budget, out_dir: Path
        ) -> Turn:
            raise AssertionError("resume must not be called on final round")

    rec_final = run_trial(
        t_one,
        OverTimeFinalBackend(),
        LocalRunner,
        tmp_path / "trial-overtime-final",
        clock=lambda: now_last[0],
    )
    assert rec_final.outcome is Outcome.BUDGET
    assert rec_final.rounds == 1

    # 4. Time expires during start while gates pass -> gates keep RESOLVED verdict.
    now_pass = [0.0]

    class OverTimePassBackend(ScriptedBackend):
        def start(self, task: Task, workspace: Path, budget: Budget, out_dir: Path) -> Turn:
            turn = super().start(task, workspace, budget, out_dir)
            now_pass[0] += 10.0
            return turn

    rec_pass = run_trial(
        t_multi,
        OverTimePassBackend(steps=["oracle"]),
        LocalRunner,
        tmp_path / "trial-overtime-pass",
        clock=lambda: now_pass[0],
    )
    assert rec_pass.outcome is Outcome.RESOLVED
    assert rec_pass.rounds == 1


def test_trial_runner_factory_error_is_infra_error(tmp_path: Path) -> None:
    task = _local_task_01(max_gate_rounds=2)

    def broken_runner(_ws: Path) -> Runner:
        raise RuntimeError("docker daemon down")

    record = run_trial(
        task, ScriptedBackend(steps=["oracle"]), broken_runner, tmp_path / "trial-runner-err"
    )
    assert record.outcome is Outcome.INFRA_ERROR
    assert record.rounds == 1
    assert record.round_verdicts[0].infra_error
    assert read_record(tmp_path / "trial-runner-err" / "record.json") == record


def test_trial_gate_infra_error_stops_immediately(tmp_path: Path) -> None:
    task = _local_task_01(max_gate_rounds=3)

    class TimeoutRunner:
        def run(
            self,
            argv: Sequence[str],
            *,
            cwd: str = ".",
            timeout_s: float = 60.0,
            env: Mapping[str, str] | None = None,
        ) -> CommandResult:
            del argv, cwd, timeout_s, env
            return CommandResult(
                argv=("python",),
                exit_code=-1,
                stdout="",
                stderr="timed out",
                duration_s=1.0,
                timed_out=True,
            )

    record = run_trial(
        task,
        ScriptedBackend(steps=["noop", "oracle"]),
        lambda _ws: TimeoutRunner(),
        tmp_path / "trial-gate-err",
    )
    assert record.outcome is Outcome.INFRA_ERROR
    assert record.rounds == 1


# -------------------------------------------------- hidden isolation guarantee


def test_backend_never_sees_hidden_path_or_content(tmp_path: Path) -> None:
    """Acceptance test: no argument or file in any directory given to backend leaks hidden/."""
    task_dir = tmp_path / "01-sample"
    shutil.copytree(FIXTURE_01, task_dir)

    sentinel = "ULTRA_SECRET_HIDDEN_SENTINEL_987654321"
    hidden_test = task_dir / "hidden" / "tests" / "test_clamp.py"
    hidden_test.write_text(
        hidden_test.read_text(encoding="utf-8")
        + "\n\ndef test_secret_marker() -> None:\n"
        + f'    assert clamp(15.0, 0.0, 10.0) == 10.0, "{sentinel}"\n',
        encoding="utf-8",
    )
    task = dataclasses.replace(
        load_task(task_dir),
        budget=Budget(max_steps=10, max_seconds=120.0, max_cost_usd=0.0, max_gate_rounds=2),
    )

    recorded_strings: list[str] = []
    recorded_dir_files: list[tuple[str, str, str]] = []
    received_out_dirs: list[Path] = []

    def _snapshot_dir(label: str, directory: Path) -> None:
        if not directory.exists():
            return
        for path in sorted(directory.rglob("*")):
            rel = path.relative_to(directory).as_posix()
            content = path.read_text(encoding="utf-8", errors="replace") if path.is_file() else ""
            recorded_dir_files.append((label, rel, content))

    class RecordingBackend:
        name = "recording"

        def start(self, task_arg: Task, workspace: Path, budget: Budget, out_dir: Path) -> Turn:
            received_out_dirs.append(out_dir)
            recorded_strings.extend(
                [
                    task_arg.id,
                    task_arg.instruction,
                    *task_arg.protected,
                    *task_arg.source_paths,
                    str(workspace),
                    str(out_dir),
                ]
            )
            _snapshot_dir("start:workspace", workspace)
            _snapshot_dir("start:out_dir", out_dir)
            return Turn(session="rec-1", stop_reason=StopReason.DONE, usage=Usage(steps=1))

        def resume(
            self, session: str, feedback: str, workspace: Path, budget: Budget, out_dir: Path
        ) -> Turn:
            received_out_dirs.append(out_dir)
            recorded_strings.extend([session, feedback, str(workspace), str(out_dir)])
            _snapshot_dir("resume:workspace", workspace)
            _snapshot_dir("resume:out_dir", out_dir)
            return Turn(session=session, stop_reason=StopReason.DONE, usage=Usage(steps=1))

    out_dir = tmp_path / "trial-iso"
    record = run_trial(task, RecordingBackend(), LocalRunner, out_dir)
    assert record.outcome is Outcome.FAILED
    assert record.rounds == 2

    # Sanity check: the marker really ended up in gates/round-1.json (detail) on disk.
    round1_json = (out_dir / "gates" / "round-1.json").read_text(encoding="utf-8")
    assert sentinel in round1_json

    # The backend must receive its own isolated directory, never the trial out_dir with gates/.
    assert received_out_dirs == [out_dir / "backend", out_dir / "backend"]

    hidden_path_str = str(task.hidden_dir)
    hidden_posix = task.hidden_dir.as_posix()
    for text in recorded_strings:
        assert sentinel not in text
        assert hidden_path_str not in text
        assert hidden_posix not in text
        assert ".harness" not in text
        assert "hidden_tests" not in text

    assert recorded_dir_files
    for _label, rel, content in recorded_dir_files:
        assert "hidden" not in rel
        assert ".harness" not in rel
        assert "gates" not in rel
        assert sentinel not in content


# --------------------------------------------------------------- harness run CLI


def test_cli_run_resolved_failed_and_errors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out_root = tmp_path / "runs"

    code = main(
        [
            "run",
            str(FIXTURE_01),
            "--backend",
            "scripted",
            "--model",
            "demo-model",
            "--out",
            str(out_root),
            "--runner",
            "local",
            "--option",
            "steps=wrong,oracle",
        ]
    )
    assert code == EXIT_OK
    stdout = capsys.readouterr().out
    assert "outcome: resolved" in stdout
    assert "rounds: 2" in stdout
    record_line = next(line for line in stdout.splitlines() if line.startswith("record: "))
    record_path = Path(record_line.removeprefix("record: ").strip())
    assert record_path.is_file()
    loaded = read_record(record_path)
    assert loaded.outcome is Outcome.RESOLVED
    assert loaded.model == "demo-model"

    fail_code = main(
        [
            "run",
            str(FIXTURE_01),
            "--backend",
            "scripted",
            "--out",
            str(out_root),
            "--runner",
            "local",
            "--option",
            "steps=noop,noop",
        ]
    )
    assert fail_code == EXIT_FAILED
    assert "outcome: failed" in capsys.readouterr().out

    bad_opt = main(
        [
            "run",
            str(FIXTURE_01),
            "--backend",
            "scripted",
            "--option",
            "malformed_without_equals",
        ]
    )
    assert bad_opt == EXIT_ERROR
    assert "invalid --option" in capsys.readouterr().err

    bad_backend = main(["run", str(FIXTURE_01), "--backend", "no_such_backend"])
    assert bad_backend == EXIT_ERROR
    assert "Unknown backend" in capsys.readouterr().err


def test_trial_budget_exhausted_between_rounds_and_resume_exception(tmp_path: Path) -> None:
    # Step budget exhausted after turn 1 returns DONE -> stops as BUDGET without calling resume.
    task_steps = dataclasses.replace(
        _local_task_01(max_gate_rounds=3),
        budget=Budget(max_steps=2, max_seconds=120.0, max_cost_usd=0.0, max_gate_rounds=3),
    )

    class TwoStepBackend:
        name = "two-step"

        def start(self, task: Task, workspace: Path, budget: Budget, out_dir: Path) -> Turn:
            return Turn(session="s", stop_reason=StopReason.DONE, usage=Usage(steps=2))

        def resume(
            self, session: str, feedback: str, workspace: Path, budget: Budget, out_dir: Path
        ) -> Turn:
            raise AssertionError("resume must not be called when step budget is exhausted")

    rec_steps = run_trial(task_steps, TwoStepBackend(), LocalRunner, tmp_path / "trial-steps")
    assert rec_steps.outcome is Outcome.BUDGET
    assert rec_steps.rounds == 1

    # Cost budget exhausted after turn 1 returns DONE -> stops as BUDGET without calling resume.
    task_cost = dataclasses.replace(
        _local_task_01(max_gate_rounds=3),
        budget=Budget(max_steps=40, max_seconds=120.0, max_cost_usd=0.5, max_gate_rounds=3),
    )

    class CostlyBackend:
        name = "costly"

        def start(self, task: Task, workspace: Path, budget: Budget, out_dir: Path) -> Turn:
            return Turn(
                session="s", stop_reason=StopReason.DONE, usage=Usage(steps=1, cost_usd=0.5)
            )

        def resume(
            self, session: str, feedback: str, workspace: Path, budget: Budget, out_dir: Path
        ) -> Turn:
            raise AssertionError("resume must not be called when cost budget is exhausted")

    rec_cost = run_trial(task_cost, CostlyBackend(), LocalRunner, tmp_path / "trial-cost")
    assert rec_cost.outcome is Outcome.BUDGET
    assert rec_cost.rounds == 1

    # Exception raised inside resume -> gates run once more and trial ends as INFRA_ERROR.
    class ResumeCrashBackend:
        name = "resume-crash"

        def start(self, task: Task, workspace: Path, budget: Budget, out_dir: Path) -> Turn:
            return Turn(session="s", stop_reason=StopReason.DONE, usage=Usage(steps=1))

        def resume(
            self, session: str, feedback: str, workspace: Path, budget: Budget, out_dir: Path
        ) -> Turn:
            raise RuntimeError("boom on resume")

    crash_dir = tmp_path / "trial-resume-crash"
    rec_crash = run_trial(
        _local_task_01(max_gate_rounds=3), ResumeCrashBackend(), LocalRunner, crash_dir
    )
    assert rec_crash.outcome is Outcome.INFRA_ERROR
    assert rec_crash.rounds == 2
    assert read_record(crash_dir / "record.json") == rec_crash
    raw = json.loads((crash_dir / "record.json").read_text(encoding="utf-8"))
    assert "boom on resume" in raw["error"]

    # Invalid max_gate_rounds < 1 raises ValueError AND still writes record.json.
    zero_rounds_dir = tmp_path / "trial-zero"
    with pytest.raises(ValueError, match="max_gate_rounds"):
        run_trial(
            _local_task_01(max_gate_rounds=0),
            ScriptedBackend(),
            LocalRunner,
            zero_rounds_dir,
        )
    zero_record_path = zero_rounds_dir / "record.json"
    assert zero_record_path.is_file()
    zero_record = read_record(zero_record_path)
    assert zero_record.outcome is Outcome.INFRA_ERROR
    assert zero_record.rounds == 0
    zero_raw = json.loads(zero_record_path.read_text(encoding="utf-8"))
    assert "max_gate_rounds" in zero_raw["error"]


def test_trial_write_verdict_error_preserves_computed_verdict_in_record(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import harness.trial as trial_mod

    def _fail_write_verdict(_verdict: object, _path: Path) -> Path:
        raise PermissionError("cannot write gate file")

    monkeypatch.setattr(trial_mod, "write_verdict", _fail_write_verdict)
    out_dir = tmp_path / "trial-write-err"
    with pytest.raises(PermissionError, match="cannot write gate file"):
        run_trial(
            _local_task_01(max_gate_rounds=2),
            ScriptedBackend(steps=["oracle"]),
            LocalRunner,
            out_dir,
        )

    record_path = out_dir / "record.json"
    assert record_path.is_file()
    loaded = read_record(record_path)
    assert loaded.outcome is Outcome.INFRA_ERROR
    assert loaded.rounds == 1
    assert loaded.round_verdicts[0].passed is True
    raw = json.loads(record_path.read_text(encoding="utf-8"))
    assert "cannot write gate file" in raw["error"]


def test_cli_run_catches_infra_exception_as_single_line_stderr_exit_2(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    import harness.cli as cli_mod

    def _boom(*_args: object, **_kwargs: object) -> object:
        raise RuntimeError("infra boom\nsecond detail line")

    monkeypatch.setattr(cli_mod, "run_trial", _boom)
    code = main(
        [
            "run",
            str(FIXTURE_01),
            "--backend",
            "scripted",
            "--out",
            str(tmp_path / "runs"),
            "--runner",
            "local",
        ]
    )
    assert code == EXIT_ERROR
    err_lines = [line for line in capsys.readouterr().err.splitlines() if line.strip()]
    assert len(err_lines) == 1
    assert "RuntimeError" in err_lines[0]
    assert "infra boom" in err_lines[0]


def test_trial_deadline_expires_during_feedback_skips_resume(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    task = dataclasses.replace(
        _local_task_01(max_gate_rounds=3),
        budget=Budget(max_steps=40, max_seconds=5.0, max_cost_usd=0.0, max_gate_rounds=3),
    )
    now = [0.0]
    resume_called = False
    orig_feedback = Verdict.feedback

    def _slow_feedback(self: Verdict) -> str:
        now[0] += 10.0
        return orig_feedback(self)

    monkeypatch.setattr(Verdict, "feedback", _slow_feedback)

    class FailThenNeverResumeBackend:
        name = "fail-then-never-resume"

        def start(self, task: Task, workspace: Path, budget: Budget, out_dir: Path) -> Turn:
            now[0] += 1.0
            return Turn(session="s1", stop_reason=StopReason.DONE, usage=Usage(steps=1))

        def resume(
            self, session: str, feedback: str, workspace: Path, budget: Budget, out_dir: Path
        ) -> Turn:
            nonlocal resume_called
            resume_called = True
            raise AssertionError("resume must not be called when deadline expires in feedback()")

    out_dir = tmp_path / "trial-deadline-feedback"
    record = run_trial(
        task,
        FailThenNeverResumeBackend(),
        LocalRunner,
        out_dir,
        clock=lambda: now[0],
    )
    assert not resume_called
    assert record.outcome is Outcome.BUDGET
    assert record.rounds == 1
    assert record.first_failed_gate == "tests"
    assert read_record(out_dir / "record.json") == record


def test_trial_preexisting_workspace_and_backend_dirs_are_recreated_fresh(tmp_path: Path) -> None:
    # (a) Pre-existing workspace/ leads to a normal trial and a record, without stale files.
    out_ws = tmp_path / "trial-preexisting-ws"
    stale_ws = out_ws / "workspace"
    stale_ws.mkdir(parents=True)
    (stale_ws / "stale.txt").write_text("from an earlier run", encoding="utf-8")

    record_ws = run_trial(
        _local_task_01(max_gate_rounds=2),
        ScriptedBackend(steps=["oracle"]),
        LocalRunner,
        out_ws,
    )
    assert record_ws.outcome is Outcome.RESOLVED
    assert record_ws.rounds == 1
    assert not (out_ws / "workspace" / "stale.txt").exists()
    assert read_record(out_ws / "record.json") == record_ws

    # (b) Stale marker file in pre-existing backend/ is not visible to the backend at start.
    out_backend = tmp_path / "trial-preexisting-backend"
    stale_backend_dir = out_backend / "backend"
    stale_backend_dir.mkdir(parents=True)
    stale_marker = stale_backend_dir / "stale.marker"
    stale_marker.write_text("stale backend state", encoding="utf-8")

    seen_at_start: list[Path] = []

    class InspectingBackend(ScriptedBackend):
        def start(self, task: Task, workspace: Path, budget: Budget, out_dir: Path) -> Turn:
            seen_at_start.extend(out_dir.rglob("*"))
            return super().start(task, workspace, budget, out_dir)

    record_backend = run_trial(
        _local_task_01(max_gate_rounds=2),
        InspectingBackend(steps=["oracle"]),
        LocalRunner,
        out_backend,
    )
    assert seen_at_start == []
    assert not stale_marker.exists()
    assert record_backend.outcome is Outcome.RESOLVED
    assert read_record(out_backend / "record.json") == record_backend
