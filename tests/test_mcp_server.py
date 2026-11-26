"""Tests for ``harness.mcp_server`` using an in-process MCP client."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import anyio
import pytest
from mcp import Client

from harness.mcp_server import (
    ALL_VISIBLE_GATES_OK,
    create_server,
    run_visible_gates,
)
from harness.tasks import load_task
from harness.workspace import apply_overlay, create_workspace

SAMPLE_TASK_DIR = Path(__file__).parent / "fixtures" / "tasks" / "01-sample"


def _extract_text(result: Any) -> str:
    parts: list[str] = []
    for block in result.content:
        text = getattr(block, "text", None)
        if isinstance(text, str):
            parts.append(text)
    return "\n".join(parts)


def test_mcp_server_in_process_oracle_pass_and_type_error_feedback(tmp_path: Path) -> None:
    task = load_task(SAMPLE_TASK_DIR)
    ws = tmp_path / "ws"
    create_workspace(task, ws)
    apply_overlay(ws, task.oracle_dir)

    server = create_server(workspace=ws, task_path=SAMPLE_TASK_DIR / "task.toml")

    async def _run() -> tuple[list[str], str, str, str]:
        async with Client(server) as client:
            tools_res = await client.list_tools()
            tool_names = [tool.name for tool in tools_res.tools]

            oracle_res = await client.call_tool("run_gates", {})
            oracle_text = _extract_text(oracle_res)

            # Introduce a strict mypy type error in src/sample/clamp.py.
            (ws / "src" / "sample" / "clamp.py").write_text(
                'def clamp(value: float, low: float, high: float) -> float:\n    return "bad"\n',
                encoding="utf-8",
            )
            type_err_res = await client.call_tool("run_gates", {})
            type_err_text = _extract_text(type_err_res)

            # Restore oracle and tamper with a protected test file.
            apply_overlay(ws, task.oracle_dir)
            (ws / "tests" / "test_public.py").write_text("assert True\n", encoding="utf-8")
            prot_res = await client.call_tool("run_gates", {})
            prot_text = _extract_text(prot_res)

            return tool_names, oracle_text, type_err_text, prot_text

    tool_names, oracle_text, type_err_text, prot_text = anyio.run(_run)

    assert tool_names == ["run_gates"]
    assert oracle_text == ALL_VISIBLE_GATES_OK
    assert "Gate `types` did not pass" in type_err_text
    assert "Gate `protected` did not pass" in prot_text


def test_mcp_server_never_reads_hidden_dir(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Copy the sample task WITHOUT its hidden/ directory: visible gates must still pass.
    source_task = load_task(SAMPLE_TASK_DIR)
    ws_repo = tmp_path / "01-sample-clean"
    ws_repo.mkdir()
    for rel in ("task.toml", "instruction.md"):
        (ws_repo / rel).write_text(
            (SAMPLE_TASK_DIR / rel)
            .read_text(encoding="utf-8")
            .replace("01-sample", "01-sample-clean"),
            encoding="utf-8",
        )
    create_workspace(source_task, ws_repo / "repo")
    assert not (ws_repo / "hidden").exists()

    ws = tmp_path / "workspace"
    create_workspace(source_task, ws)
    apply_overlay(ws, source_task.oracle_dir)

    monkeypatch.setenv("HARNESS_TASK", str(ws_repo / "task.toml"))
    verdict = run_visible_gates(ws)
    assert verdict.passed is True
    assert [r.gate for r in verdict.results] == ["protected", "types", "tests"]


def test_mcp_server_without_harness_task_runs_types_and_visible_tests(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("HARNESS_TASK", raising=False)
    task = load_task(SAMPLE_TASK_DIR)
    ws = tmp_path / "ws"
    create_workspace(task, ws)

    # Break clamp runtime behavior while keeping valid types -> fails visible tests.
    (ws / "src" / "sample" / "clamp.py").write_text(
        "def clamp(value: float, low: float, high: float) -> float:\n    return -999.0\n",
        encoding="utf-8",
    )
    verdict_broken = run_visible_gates(ws)
    assert verdict_broken.passed is False
    assert verdict_broken.first_failure is not None
    assert verdict_broken.first_failure.gate == "tests"
    assert "FAILED" in verdict_broken.feedback()

    # Oracle passes both types and visible tests.
    apply_overlay(ws, task.oracle_dir)
    verdict_oracle = run_visible_gates(ws)
    assert verdict_oracle.passed is True
    assert [r.gate for r in verdict_oracle.results] == ["types", "tests"]


def test_mcp_server_handles_invalid_harness_task_and_missing_workspace(tmp_path: Path) -> None:
    missing = run_visible_gates(tmp_path / "no-such-ws")
    assert missing.infra_error is True

    ws = tmp_path / "ws"
    ws.mkdir()
    verdict = run_visible_gates(ws, task_path=tmp_path / "does-not-exist" / "task.toml")
    assert verdict.infra_error is True
    assert "HARNESS_TASK" in verdict.feedback()

    # Minimal typed workspace without tests/ passes types and skips missing tests/.
    (ws / "mod.py").write_text("def inc(x: int) -> int:\n    return x + 1\n", encoding="utf-8")
    no_tests = run_visible_gates(ws)
    assert no_tests.passed is True
    assert [r.gate for r in no_tests.results] == ["types", "tests"]
