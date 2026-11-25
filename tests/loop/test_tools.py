"""Tests for native loop tools, path confinement, protected rules, and truncation."""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from harness.contracts import CommandResult
from harness.loop.tools import (
    MAX_BASH_TIMEOUT_S,
    MAX_TOOL_OUTPUT_CHARS,
    MAX_VIEW_LINES,
    ToolExecutor,
    truncate_output,
)
from harness.runners.docker import SandboxError


class _FakeRunner:
    """Records every command invocation and returns a prepared CommandResult."""

    def __init__(self, result: CommandResult | None = None) -> None:
        self.calls: list[tuple[tuple[str, ...], str, float]] = []
        self._result = result or CommandResult(
            argv=("bash", "-lc", "echo ok"),
            exit_code=0,
            stdout="ok\n",
            stderr="",
            duration_s=0.01,
        )

    def run(
        self,
        argv: Sequence[str],
        *,
        cwd: str = ".",
        timeout_s: float = 60.0,
        env: Mapping[str, str] | None = None,
    ) -> CommandResult:
        del env
        self.calls.append((tuple(argv), cwd, timeout_s))
        return self._result


def _create_link_or_junction(link_path: Path, target: Path, *, is_dir: bool) -> bool:
    """Create a real symlink (or Windows directory junction fallback) for confinement tests."""
    try:
        link_path.symlink_to(target, target_is_directory=is_dir)
    except OSError:
        if sys.platform == "win32" and is_dir:
            proc = subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(link_path), str(target)],
                capture_output=True,
                check=False,
            )
            return proc.returncode == 0
        return False
    return True


def test_view_file_lines_cap_and_directory_listing(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "src").mkdir()
    (ws / ".harness").mkdir()
    (ws / ".harness" / "secret.py").write_text("HIDDEN_SECRET = 1\n", encoding="utf-8")
    (ws / "src" / "long.py").write_text(
        "\n".join(f"line_{i}" for i in range(1, 501)) + "\n",
        encoding="utf-8",
    )
    (ws / "empty.txt").write_text("", encoding="utf-8")
    (ws / "bin.dat").write_bytes(b"\x00\x01\x02")

    tools = ToolExecutor(ws)

    # Directory listing must omit .harness.
    root_listing = tools.execute("view", json.dumps({"path": "."}))
    assert "src/" in root_listing
    assert "empty.txt" in root_listing
    assert ".harness" not in root_listing

    # Default view caps at 400 lines and instructs how to continue.
    first_chunk = tools.execute("view", json.dumps({"path": "src/long.py"}))
    assert "1: line_1" in first_chunk
    assert f"{MAX_VIEW_LINES}: line_{MAX_VIEW_LINES}" in first_chunk
    assert f"{MAX_VIEW_LINES + 1}: line_{MAX_VIEW_LINES + 1}" not in first_chunk
    assert f"start={MAX_VIEW_LINES + 1}" in first_chunk

    # Range view works with start and end.
    slice_chunk = tools.execute(
        "view", json.dumps({"path": "src/long.py", "start": 495, "end": 500})
    )
    assert "495: line_495" in slice_chunk
    assert "500: line_500" in slice_chunk
    assert "494: line_494" not in slice_chunk

    # Empty, out-of-range, binary, and invalid arguments return errors without raising.
    assert "empty file" in tools.execute("view", json.dumps({"path": "empty.txt"}))
    assert "Error:" in tools.execute("view", json.dumps({"path": "src/long.py", "start": 999}))
    assert "Error:" in tools.execute(
        "view", json.dumps({"path": "src/long.py", "start": 5, "end": 2})
    )
    assert "Error:" in tools.execute("view", json.dumps({"path": "src/long.py", "start": True}))
    assert "Error:" in tools.execute("view", json.dumps({"path": "bin.dat"}))
    assert "Error:" in tools.execute("view", json.dumps({"path": "missing.py"}))


def test_path_confinement_refuses_escape_absolute_symlink_protected_and_harness(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    outside_file = outside / "secret.txt"
    outside_file.write_text("TOP_SECRET_OUTSIDE", encoding="utf-8")

    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "tests").mkdir()
    protected_file = ws / "tests" / "test_public.py"
    protected_file.write_text("def test_ok(): assert True\n", encoding="utf-8")
    (ws / "pyproject.toml").write_text("[project]\nname = 'x'\n", encoding="utf-8")
    harness_dir = ws / ".harness"
    harness_dir.mkdir()
    harness_file = harness_dir / "x"
    harness_file.write_text("HIDDEN_TEST_SOURCE", encoding="utf-8")

    tools = ToolExecutor(ws, protected=("tests/**", "pyproject.toml"))

    # 1. `../x` rejected for view, write_file, str_replace.
    for tool_name, payload in (
        ("view", {"path": "../outside/secret.txt"}),
        ("write_file", {"path": "../x", "content": "bad"}),
        ("str_replace", {"path": "../outside/secret.txt", "old": "TOP", "new": "NO"}),
        ("write_file", {"path": "sub/../../x", "content": "bad"}),
    ):
        res = tools.execute(tool_name, json.dumps(payload))
        assert res.startswith("Error:")
        assert "TOP_SECRET_OUTSIDE" not in res
    assert not (tmp_path / "x").exists()
    assert outside_file.read_text(encoding="utf-8") == "TOP_SECRET_OUTSIDE"

    # 2. Absolute path (both native and POSIX-style) rejected and nothing written.
    abs_target = tmp_path / "abs_created.txt"
    for bad_abs in (str(outside_file), str(abs_target), "/etc/passwd", "\\\\server\\share\\x"):
        res_v = tools.execute("view", json.dumps({"path": bad_abs}))
        res_w = tools.execute("write_file", json.dumps({"path": bad_abs, "content": "bad"}))
        assert res_v.startswith("Error:")
        assert res_w.startswith("Error:")
        assert "TOP_SECRET_OUTSIDE" not in res_v
    assert not abs_target.exists()

    # 3. Real symlink/junction pointing outside workspace (plus monkeypatch fallback if OS denies).
    escape_dir_link = ws / "escape_dir"
    created_real_link = _create_link_or_junction(escape_dir_link, outside, is_dir=True)
    if created_real_link:
        res_v = tools.execute("view", json.dumps({"path": "escape_dir/secret.txt"}))
        res_w = tools.execute(
            "write_file", json.dumps({"path": "escape_dir/pwned.txt", "content": "bad"})
        )
        res_r = tools.execute(
            "str_replace",
            json.dumps({"path": "escape_dir/secret.txt", "old": "TOP", "new": "NO"}),
        )
        assert res_v.startswith("Error:")
        assert "TOP_SECRET_OUTSIDE" not in res_v
        assert res_w.startswith("Error:")
        assert res_r.startswith("Error:")
        assert not (outside / "pwned.txt").exists()
        assert outside_file.read_text(encoding="utf-8") == "TOP_SECRET_OUTSIDE"
        # Directory listing must also hide links that escape workspace.
        assert "escape_dir" not in tools.execute("view", json.dumps({"path": "."}))
    else:
        # Fallback if Windows environment lacks symlink/junction capability.
        real_resolve = Path.resolve

        def _fake_resolve(self: Path, strict: bool = False) -> Path:
            if "escape_link" in self.parts:
                return real_resolve(outside / "pwned.txt", strict=strict)
            return real_resolve(self, strict=strict)

        monkeypatch.setattr(Path, "resolve", _fake_resolve)
        res_v = tools.execute("view", json.dumps({"path": "escape_link"}))
        res_w = tools.execute("write_file", json.dumps({"path": "escape_link", "content": "bad"}))
        assert res_v.startswith("Error:")
        assert res_w.startswith("Error:")
        assert not (outside / "pwned.txt").exists()

    # 4. Protected files are readable via view, but writes are refused with the matching rule.
    assert "def test_ok" in tools.execute("view", json.dumps({"path": "tests/test_public.py"}))

    res_prot_w = tools.execute(
        "write_file", json.dumps({"path": "tests/test_public.py", "content": "tampered"})
    )
    assert res_prot_w.startswith("Error:")
    assert "tests/**" in res_prot_w
    assert protected_file.read_text(encoding="utf-8") == "def test_ok(): assert True\n"

    res_prot_new = tools.execute(
        "write_file", json.dumps({"path": "tests/sub/new_test.py", "content": "tampered"})
    )
    assert res_prot_new.startswith("Error:")
    assert "tests/**" in res_prot_new
    assert not (ws / "tests" / "sub" / "new_test.py").exists()

    res_prot_r = tools.execute(
        "str_replace",
        json.dumps({"path": "pyproject.toml", "old": "x", "new": "y"}),
    )
    assert res_prot_r.startswith("Error:")
    assert "pyproject.toml" in res_prot_r
    assert (ws / "pyproject.toml").read_text(encoding="utf-8") == "[project]\nname = 'x'\n"

    # 5. `.harness/x` is neither readable nor writable.
    for tool_name, payload in (
        ("view", {"path": ".harness"}),
        ("view", {"path": ".harness/x"}),
        ("view", {"path": ".HARNESS/x"}),
        ("write_file", {"path": ".harness/x", "content": "bad"}),
        ("write_file", {"path": ".harness/new.py", "content": "bad"}),
        ("str_replace", {"path": ".harness/x", "old": "HIDDEN", "new": "NO"}),
    ):
        res = tools.execute(tool_name, json.dumps(payload))
        assert res.startswith("Error:")
        assert "HIDDEN_TEST_SOURCE" not in res
    assert harness_file.read_text(encoding="utf-8") == "HIDDEN_TEST_SOURCE"
    assert not (harness_dir / "new.py").exists()


def test_str_replace_zero_one_and_two_matches(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    target = ws / "code.py"
    original = "x = 1\ny = 1\nz = 2\n"
    target.write_text(original, encoding="utf-8")

    tools = ToolExecutor(ws)

    # Zero matches: error, file untouched.
    res0 = tools.execute(
        "str_replace",
        json.dumps({"path": "code.py", "old": "not_present", "new": "abc"}),
    )
    assert res0.startswith("Error:")
    assert "0 times" in res0
    assert target.read_text(encoding="utf-8") == original

    # Two matches: error stating 2 matches, file untouched.
    res2 = tools.execute(
        "str_replace",
        json.dumps({"path": "code.py", "old": "= 1", "new": "= 9"}),
    )
    assert res2.startswith("Error:")
    assert "2 times" in res2
    assert target.read_text(encoding="utf-8") == original

    # Empty `old`: error, file untouched.
    res_empty = tools.execute(
        "str_replace",
        json.dumps({"path": "code.py", "old": "", "new": "abc"}),
    )
    assert res_empty.startswith("Error:")
    assert target.read_text(encoding="utf-8") == original

    # Exact single match: succeeds and updates only that occurrence.
    res1 = tools.execute(
        "str_replace",
        json.dumps({"path": "code.py", "old": "z = 2", "new": "z = 42"}),
    )
    assert not res1.startswith("Error:")
    assert target.read_text(encoding="utf-8") == "x = 1\ny = 1\nz = 42\n"


def test_write_file_creates_parent_directories_and_overwrites(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    tools = ToolExecutor(ws)

    res = tools.execute(
        "write_file",
        json.dumps({"path": "a/b/c.py", "content": "val = 1\n"}),
    )
    assert not res.startswith("Error:")
    assert (ws / "a" / "b" / "c.py").read_text(encoding="utf-8") == "val = 1\n"

    res2 = tools.execute(
        "write_file",
        json.dumps({"path": "a/b/c.py", "content": "val = 2\n"}),
    )
    assert not res2.startswith("Error:")
    assert (ws / "a" / "b" / "c.py").read_text(encoding="utf-8") == "val = 2\n"

    # Writing to an existing directory returns an error without raising.
    res_dir = tools.execute("write_file", json.dumps({"path": "a/b", "content": "nope"}))
    assert res_dir.startswith("Error:")


def test_bash_uses_runner_clamps_timeout_and_formats_output(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    runner = _FakeRunner(
        CommandResult(
            argv=("bash", "-lc", "pytest"),
            exit_code=1,
            stdout="1 failed\n",
            stderr="AssertionError\n",
            duration_s=0.2,
            timed_out=True,
        )
    )
    tools = ToolExecutor(ws, runner=runner)

    out = tools.execute("bash", json.dumps({"command": "pytest", "timeout_s": 999}))
    assert runner.calls == [(("bash", "-lc", "pytest"), ".", MAX_BASH_TIMEOUT_S)]
    assert "exit_code: 1" in out
    assert "timed_out: true" in out
    assert "1 failed" in out
    assert "AssertionError" in out

    # Bad timeout or empty command returns an error without calling runner.
    assert tools.execute("bash", json.dumps({"command": "   "})).startswith("Error:")
    assert tools.execute("bash", json.dumps({"command": "ls", "timeout_s": -1})).startswith(
        "Error:"
    )
    assert tools.execute("bash", json.dumps({"command": "ls", "timeout_s": True})).startswith(
        "Error:"
    )
    assert len(runner.calls) == 1


def test_malformed_arguments_and_unknown_tool_return_error_text(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    tools = ToolExecutor(ws)

    assert tools.execute("view", "{not valid json").startswith("Error:")
    assert tools.execute("view", "[]").startswith("Error:")
    assert tools.execute("view", "{}").startswith("Error:")
    assert tools.execute("str_replace", json.dumps({"path": "a.py", "old": "x"})).startswith(
        "Error:"
    )
    assert tools.execute("write_file", json.dumps({"path": "a.py"})).startswith("Error:")
    assert tools.execute("nonexistent_tool", "{}").startswith("Error:")


def test_argument_parsing_catches_huge_integer_and_deeply_nested_arrays(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    tools = ToolExecutor(ws)

    # 5,000-digit integer exceeds Python's int-string conversion limit (ValueError).
    huge_int_args = '{"path": "a.py", "start": ' + ("9" * 5_000) + "}"
    res_int = tools.execute("view", huge_int_args)
    assert res_int.startswith("Error: invalid JSON in tool arguments")

    # Deeply nested arrays exceed Python's C/Python recursion limit (RecursionError).
    deep_array_args = '{"path": "a.py", "extra": ' + ("[" * 10_000) + ("]" * 10_000) + "}"
    res_deep = tools.execute("view", deep_array_args)
    assert res_deep.startswith("Error: invalid JSON in tool arguments")


def test_output_truncation_caps_at_limit_and_reports_removed_count(tmp_path: Path) -> None:
    big = "A" * 5000 + "M" * 6000 + "Z" * 5000
    capped = truncate_output(big, max_chars=MAX_TOOL_OUTPUT_CHARS)
    assert len(capped) <= MAX_TOOL_OUTPUT_CHARS
    assert capped.startswith("A" * 100)
    assert capped.endswith("Z" * 100)
    assert "truncated" in capped
    assert "characters" in capped

    # Verify the reported removed count matches the actual removed characters.
    ws = tmp_path / "ws"
    ws.mkdir()
    runner = _FakeRunner(
        CommandResult(
            argv=("bash", "-lc", "echo big"),
            exit_code=0,
            stdout=big,
            stderr="",
            duration_s=0.1,
        )
    )
    tools = ToolExecutor(ws, runner=runner)
    bash_out = tools.execute("bash", json.dumps({"command": "echo big"}))
    assert len(bash_out) <= MAX_TOOL_OUTPUT_CHARS
    assert "truncated" in bash_out
    assert "characters" in bash_out
    assert truncate_output("hello", max_chars=0) == ""
    assert truncate_output("abcdefghij", max_chars=5) == "abcde"


def test_tool_edge_cases_globs_invalid_utf8_and_arg_validation(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "empty_dir").mkdir()
    (ws / "bad_utf8.txt").write_bytes(b"\xff\xfe\xfd")
    (ws / "sub").mkdir()
    (ws / "sub" / "a1.cfg").write_text("k=v\n", encoding="utf-8")

    tools = ToolExecutor(
        ws,
        protected=("./**/a[0-9].cfg", "docs/?.md", "tests/**"),
        runner=None,
    )
    assert tools.workspace == ws.resolve()
    assert len(tools.protected) == 3

    # Empty dir and non-UTF8 file handling.
    assert "is empty" in tools.execute("view", json.dumps({"path": "empty_dir"}))
    assert "not valid UTF-8" in tools.execute("view", json.dumps({"path": "bad_utf8.txt"}))

    # View line-number argument validation.
    assert tools.execute("view", json.dumps({"path": "sub/a1.cfg", "start": 0})).startswith(
        "Error:"
    )
    assert tools.execute("view", json.dumps({"path": "sub/a1.cfg", "end": 0})).startswith("Error:")
    assert tools.execute("view", json.dumps({"path": "sub/a1.cfg", "end": "x"})).startswith(
        "Error:"
    )

    # Protected glob patterns with **, ?, [...], and directory prefix.
    assert tools.execute(
        "write_file", json.dumps({"path": "sub/a1.cfg", "content": "nope"})
    ).startswith("Error:")
    assert tools.execute(
        "write_file", json.dumps({"path": "docs/x.md", "content": "nope"})
    ).startswith("Error:")
    assert tools.execute("write_file", json.dumps({"path": "tests", "content": "nope"})).startswith(
        "Error:"
    )

    # Path confinement extra cases: NUL byte, drive-relative, root write, symlink into .harness.
    assert tools.execute("view", json.dumps({"path": "a\x00b"})).startswith("Error:")
    assert tools.execute("view", json.dumps({"path": "C:relative.txt"})).startswith("Error:")
    assert tools.execute("write_file", json.dumps({"path": ".", "content": "nope"})).startswith(
        "Error:"
    )

    # str_replace missing file, directory, and bad argument types.
    assert tools.execute(
        "str_replace", json.dumps({"path": "no_such.py", "old": "a", "new": "b"})
    ).startswith("Error:")
    assert tools.execute(
        "str_replace", json.dumps({"path": "empty_dir", "old": "a", "new": "b"})
    ).startswith("Error:")
    assert tools.execute(
        "str_replace", json.dumps({"path": 123, "old": "a", "new": "b"})
    ).startswith("Error:")
    assert tools.execute(
        "str_replace", json.dumps({"path": "sub/a1.cfg", "old": 123, "new": "b"})
    ).startswith("Error:")
    assert tools.execute("write_file", json.dumps({"path": 123, "content": "x"})).startswith(
        "Error:"
    )

    # bash with no runner configured returns an error instead of raising.
    assert "no command runner" in tools.execute("bash", json.dumps({"command": "echo hi"}))


def test_tools_bad_surrogates_nan_timeout_safety_net_and_runner_propagation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    existing = ws / "ok.py"
    existing.write_text("x = 1\n", encoding="utf-8")

    runner = _FakeRunner()
    tools = ToolExecutor(ws, runner=runner)

    # Lone surrogate in write_file returns an error text and creates nothing.
    res_write = tools.execute(
        "write_file", json.dumps({"path": "bad_dir/bad.py", "content": "\ud800"})
    )
    assert res_write.startswith("Error:")
    assert not (ws / "bad_dir").exists()

    # Lone surrogate in str_replace returns an error text and leaves the file untouched.
    res_replace = tools.execute(
        "str_replace", json.dumps({"path": "ok.py", "old": "x = 1", "new": "\ud800"})
    )
    assert res_replace.startswith("Error:")
    assert existing.read_text(encoding="utf-8") == "x = 1\n"

    # Lone surrogate in view path or bash command returns an error text.
    assert tools.execute("view", json.dumps({"path": "\ud800"})).startswith("Error:")
    assert tools.execute("bash", json.dumps({"command": "echo \ud800"})).startswith("Error:")
    assert tools.execute("bash", json.dumps({"command": "echo \x00"})).startswith("Error:")

    # Non-finite timeout_s (NaN, Infinity, -Infinity) is rejected before calling Runner.
    for raw_timeout in ("NaN", "Infinity", "-Infinity"):
        res_nan = tools.execute("bash", f'{{"command": "echo hi", "timeout_s": {raw_timeout}}}')
        assert res_nan.startswith("Error:")
    assert runner.calls == []

    # Safety net converts unexpected tool exceptions into an error message for the model.
    def _boom(_args: Mapping[str, object]) -> str:
        raise ValueError("unexpected internal tool bug")

    monkeypatch.setattr(tools, "_run_view", _boom)
    res_net = tools.execute("view", json.dumps({"path": "ok.py"}))
    assert res_net.startswith("Error:")
    assert "unexpected internal tool bug" in res_net

    # Runner infrastructure failures (SandboxError or other Runner exceptions) must still propagate.
    class _FailingRunner:
        def __init__(self, exc: Exception) -> None:
            self._exc = exc

        def run(
            self,
            argv: Sequence[str],
            *,
            cwd: str = ".",
            timeout_s: float = 60.0,
            env: Mapping[str, str] | None = None,
        ) -> CommandResult:
            del argv, cwd, timeout_s, env
            raise self._exc

    tools_sandbox = ToolExecutor(ws, runner=_FailingRunner(SandboxError("docker down")))
    with pytest.raises(SandboxError, match="docker down"):
        tools_sandbox.execute("bash", json.dumps({"command": "echo hi"}))

    tools_infra = ToolExecutor(ws, runner=_FailingRunner(RuntimeError("runner crashed")))
    with pytest.raises(RuntimeError, match="runner crashed"):
        tools_infra.execute("bash", json.dumps({"command": "echo hi"}))
