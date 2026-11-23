from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from harness.cli import EXIT_ERROR, EXIT_FAILED, EXIT_OK, main
from harness.tasks import load_task
from harness.workspace import apply_overlay, create_workspace

FIXTURE_TASK = Path(__file__).parent.parent / "fixtures" / "tasks" / "01-sample"


def _prepare(tmp_path: Path, *, overlay: str | None = None) -> tuple[Path, Path]:
    task_dir = tmp_path / "01-sample"
    shutil.copytree(FIXTURE_TASK, task_dir)
    task = load_task(task_dir)
    ws = create_workspace(task, tmp_path / "ws")
    if overlay is not None:
        apply_overlay(ws, task.root / overlay)
    return task_dir, ws


def test_cli_gate_pass_returns_zero_and_prints_lines(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    task_dir, ws = _prepare(tmp_path, overlay="oracle")

    code = main(["gate", str(ws), "--task", str(task_dir), "--runner", "local"])
    out = capsys.readouterr().out

    assert code == EXIT_OK
    lines = out.strip().splitlines()
    assert len(lines) == 3
    assert lines[0].startswith("PASS protected ")
    assert lines[1].startswith("PASS tests ")
    assert lines[2].startswith("PASS types ")


def test_cli_gate_fail_returns_one_and_prints_feedback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    task_dir, ws = _prepare(tmp_path)

    code = main(["gate", str(ws), "--task", str(task_dir)])
    out = capsys.readouterr().out

    assert code == EXIT_FAILED
    assert "PASS protected " in out
    assert "FAIL tests " in out
    assert "Gate `tests` did not pass" in out
    assert "FAILED test_clamp.py::" in out


def test_cli_gate_json_output_includes_detail_and_one_entry_per_gate(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    task_dir, ws = _prepare(tmp_path)

    code = main(["gate", str(ws), "--task", str(task_dir), "--json"])
    out = capsys.readouterr().out

    assert code == EXIT_FAILED
    data = json.loads(out)
    assert data["passed"] is False
    assert data["infra_error"] is False
    assert [entry["gate"] for entry in data["results"]] == ["protected", "tests"]
    assert data["results"][0]["status"] == "pass"
    assert data["results"][1]["status"] == "fail"
    assert data["results"][1]["detail"]


def test_cli_gate_error_returns_two(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    task_dir, ws = _prepare(tmp_path, overlay="oracle")
    shutil.rmtree(task_dir / "hidden" / "tests")

    code = main(["gate", str(ws), "--task", str(task_dir)])
    out = capsys.readouterr().out

    assert code == EXIT_ERROR
    assert "ERROR tests " in out


def test_cli_gate_unregistered_gate_errors_without_only_and_skips_with_only(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    task_dir, ws = _prepare(tmp_path, overlay="oracle")
    (task_dir / "task.toml").write_text(
        (
            'id = "01-sample"\n'
            "[workspace]\n"
            'protected = ["tests/**", "pyproject.toml"]\n'
            'source_paths = ["src"]\n'
            "[gates]\n"
            'order = ["protected", "tests", "types", "properties", "fuzz"]\n'
        ),
        encoding="utf-8",
    )

    code_err = main(["gate", str(ws), "--task", str(task_dir)])
    captured_err = capsys.readouterr()
    assert code_err == EXIT_ERROR
    assert "properties" in captured_err.err

    code_ok = main(["gate", str(ws), "--task", str(task_dir), "--only", "protected,tests,types"])
    captured_ok = capsys.readouterr()
    assert code_ok == EXIT_OK
    assert "skipping unregistered gate 'properties'" in captured_ok.out
    assert "skipping unregistered gate 'fuzz'" in captured_ok.out
    assert "PASS protected " in captured_ok.out
    assert "PASS tests " in captured_ok.out
    assert "PASS types " in captured_ok.out

    code_json = main(
        ["gate", str(ws), "--task", str(task_dir), "--only", "protected,tests,types", "--json"]
    )
    captured_json = capsys.readouterr()
    assert code_json == EXIT_OK
    payload = json.loads(captured_json.out)
    assert payload["passed"] is True
    assert [r["gate"] for r in payload["results"]] == ["protected", "tests", "types"]
    assert "skipping unregistered gate 'properties'" in captured_json.err


def test_cli_gate_bad_usage_and_missing_paths_return_two(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    task_dir, ws = _prepare(tmp_path)

    assert main(["gate", str(tmp_path / "missing-ws"), "--task", str(task_dir)]) == EXIT_ERROR
    assert "workspace" in capsys.readouterr().err

    assert main(["gate", str(ws), "--task", str(tmp_path / "missing-task")]) == EXIT_ERROR
    assert "task.toml" in capsys.readouterr().err

    assert main(["gate", str(ws), "--task", str(task_dir), "--only", "bogus"]) == EXIT_ERROR
    assert "bogus" in capsys.readouterr().err

    assert main(["gate", str(ws), "--task", str(task_dir), "--only", " , "]) == EXIT_ERROR
    capsys.readouterr()

    with pytest.raises(SystemExit) as exc:
        main(["gate", str(ws), "--task", str(task_dir), "--runner", "docker"])
    assert exc.value.code == EXIT_ERROR


def test_cli_gate_only_with_unregistered_known_gate_skips_it_with_note(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    task_dir, ws = _prepare(tmp_path, overlay="oracle")

    code = main(["gate", str(ws), "--task", str(task_dir), "--only", "tests,properties"])
    out = capsys.readouterr().out
    assert code == EXIT_OK
    assert "skipping unregistered gate 'properties'" in out
    assert "PASS tests " in out
    assert "PASS protected " not in out

    code_json = main(["gate", str(ws), "--task", str(task_dir), "--only", "fuzz,types", "--json"])
    captured = capsys.readouterr()
    assert code_json == EXIT_OK
    assert [r["gate"] for r in json.loads(captured.out)["results"]] == ["types"]
    assert captured.err.count("skipping unregistered gate 'fuzz'") == 1


def test_cli_gate_only_with_nothing_registered_left_is_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    task_dir, ws = _prepare(tmp_path, overlay="oracle")

    code = main(["gate", str(ws), "--task", str(task_dir), "--only", "properties,fuzz"])
    captured = capsys.readouterr()
    assert code == EXIT_ERROR
    assert "skipping unregistered gate 'properties'" in captured.out
    assert "no task gates matched --only" in captured.err
