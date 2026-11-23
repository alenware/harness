from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

from harness import cli, image
from harness.contracts import CommandResult


def test_image_name_default_and_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HARNESS_IMAGE", raising=False)
    assert image.image_name() == image.DEFAULT_IMAGE

    monkeypatch.setenv("HARNESS_IMAGE", "   ")
    assert image.image_name() == image.DEFAULT_IMAGE

    monkeypatch.setenv("HARNESS_IMAGE", "harness-gates:ci")
    assert image.image_name() == "harness-gates:ci"


def test_default_docker_context(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    docker_dir = tmp_path / "docker"
    docker_dir.mkdir()
    (docker_dir / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    assert image.default_docker_context() == docker_dir

    empty_dir = tmp_path / "other"
    empty_dir.mkdir()
    monkeypatch.chdir(empty_dir)
    fallback = image.default_docker_context()
    assert fallback.name == "docker"


def test_docker_available_variants(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shutil, "which", lambda _cmd: None)
    assert image.docker_available() is False

    monkeypatch.setattr(shutil, "which", lambda _cmd: "/usr/bin/docker")
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *_a, **_kw: subprocess.CompletedProcess(["docker", "info"], 0, b"", b""),
    )
    assert image.docker_available() is True

    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *_a, **_kw: subprocess.CompletedProcess(["docker", "info"], 1, b"", b"err"),
    )
    assert image.docker_available() is False

    def raise_timeout(*_a: object, **_kw: object) -> subprocess.CompletedProcess[bytes]:
        raise subprocess.TimeoutExpired(["docker", "info"], 30)

    monkeypatch.setattr(subprocess, "run", raise_timeout)
    assert image.docker_available() is False

    def raise_oserror(*_a: object, **_kw: object) -> subprocess.CompletedProcess[bytes]:
        raise OSError("boom")

    monkeypatch.setattr(subprocess, "run", raise_oserror)
    assert image.docker_available() is False


def test_image_exists_variants(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shutil, "which", lambda _cmd: None)
    assert image.image_exists("harness-gates:local") is False

    monkeypatch.setattr(shutil, "which", lambda _cmd: "/usr/bin/docker")
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *_a, **_kw: subprocess.CompletedProcess(["docker"], 0, b"[]", b""),
    )
    assert image.image_exists("harness-gates:local") is True

    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *_a, **_kw: subprocess.CompletedProcess(["docker"], 1, b"", b"missing"),
    )
    assert image.image_exists("harness-gates:local") is False

    def raise_timeout(*_a: object, **_kw: object) -> subprocess.CompletedProcess[bytes]:
        raise subprocess.TimeoutExpired(["docker"], 30)

    monkeypatch.setattr(subprocess, "run", raise_timeout)
    assert image.image_exists("harness-gates:local") is False


def test_build_image_success_and_errors(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    captured: list[list[str]] = []

    def fake_run(cmd: list[str], **_kw: object) -> subprocess.CompletedProcess[bytes]:
        captured.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, b"built\r\n", b"")

    monkeypatch.setattr(subprocess, "run", fake_run)
    res = image.build_image("harness-gates:test", tmp_path)
    assert captured == [["docker", "build", "-t", "harness-gates:test", str(tmp_path)]]
    assert res.exit_code == 0
    assert res.stdout == "built\n"
    assert res.timed_out is False

    def raise_missing(*_a: object, **_kw: object) -> subprocess.CompletedProcess[bytes]:
        raise FileNotFoundError("docker")

    monkeypatch.setattr(subprocess, "run", raise_missing)
    res_missing = image.build_image("harness-gates:test", tmp_path)
    assert res_missing.exit_code == 127
    assert "not found" in res_missing.stderr

    def raise_timeout(*_a: object, **_kw: object) -> subprocess.CompletedProcess[bytes]:
        raise subprocess.TimeoutExpired(["docker"], 1, output=b"part\r\n", stderr="err\r\n")

    monkeypatch.setattr(subprocess, "run", raise_timeout)
    res_timeout = image.build_image("harness-gates:test", tmp_path, timeout_s=1.0)
    assert res_timeout.timed_out is True
    assert res_timeout.exit_code == -1
    assert res_timeout.stdout == "part\n"
    assert res_timeout.stderr == "err\n"


def test_check_image_success_and_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: list[list[str]] = []

    def fake_run(cmd: list[str], **_kw: object) -> subprocess.CompletedProcess[bytes]:
        captured.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, b"pytest 9.2.0\n", b"")

    monkeypatch.setattr(subprocess, "run", fake_run)
    res = image.check_image("harness-gates:test")
    assert res.exit_code == 0
    assert res.stdout == "pytest 9.2.0\n"
    assert "--network" in captured[0]
    assert "none" in captured[0]
    assert "--user" in captured[0]
    assert "1000:1000" in captured[0]

    def raise_missing(*_a: object, **_kw: object) -> subprocess.CompletedProcess[bytes]:
        raise FileNotFoundError("docker")

    monkeypatch.setattr(subprocess, "run", raise_missing)
    assert image.check_image("harness-gates:test").exit_code == 127

    def raise_timeout(*_a: object, **_kw: object) -> subprocess.CompletedProcess[bytes]:
        raise subprocess.TimeoutExpired(["docker"], 1, output=None, stderr=b"slow")

    monkeypatch.setattr(subprocess, "run", raise_timeout)
    res_timeout = image.check_image("harness-gates:test", timeout_s=1.0)
    assert res_timeout.timed_out is True
    assert res_timeout.exit_code == -1
    assert res_timeout.stderr == "slow"


def test_cli_image_no_subcommand(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["image"]) == cli.EXIT_ERROR
    assert "usage: harness image" in capsys.readouterr().out


def test_cli_image_build_paths(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # Missing Dockerfile
    assert cli.main(["image", "build", "--context", str(tmp_path)]) == cli.EXIT_ERROR
    assert "Dockerfile not found" in capsys.readouterr().err

    (tmp_path / "Dockerfile").write_text("FROM scratch\n", encoding="utf-8")

    # Docker unavailable
    monkeypatch.setattr(cli, "docker_available", lambda: False)
    assert cli.main(["image", "build", "--context", str(tmp_path)]) == cli.EXIT_ERROR
    assert "Docker is not installed" in capsys.readouterr().err

    # Build fails
    monkeypatch.setattr(cli, "docker_available", lambda: True)
    monkeypatch.setattr(
        cli,
        "build_image",
        lambda _n, _c: CommandResult(("docker",), 1, "", "build boom", 0.1),
    )
    assert (
        cli.main(["image", "build", "--context", str(tmp_path), "--image", "img:1"])
        == cli.EXIT_ERROR
    )
    assert "build boom" in capsys.readouterr().err

    # Build succeeds
    monkeypatch.setattr(
        cli,
        "build_image",
        lambda _n, _c: CommandResult(("docker",), 0, "ok", "", 0.1),
    )
    assert (
        cli.main(["image", "build", "--context", str(tmp_path), "--image", "img:1"]) == cli.EXIT_OK
    )
    assert capsys.readouterr().out.strip() == "img:1"


def test_cli_image_check_paths(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(cli, "docker_available", lambda: False)
    assert cli.main(["image", "check"]) == cli.EXIT_ERROR
    assert "Docker is not installed" in capsys.readouterr().err

    monkeypatch.setattr(cli, "docker_available", lambda: True)
    monkeypatch.setattr(cli, "image_exists", lambda _n: False)
    assert cli.main(["image", "check", "--image", "img:missing"]) == cli.EXIT_ERROR
    err = capsys.readouterr().err
    assert "img:missing" in err
    assert "harness image build" in err

    monkeypatch.setattr(cli, "image_exists", lambda _n: True)
    monkeypatch.setattr(
        cli,
        "check_image",
        lambda _n: CommandResult(("docker",), 1, "", "ModuleNotFoundError: atheris", 0.2),
    )
    assert cli.main(["image", "check", "--image", "img:bad"]) == cli.EXIT_ERROR
    assert "atheris" in capsys.readouterr().err

    monkeypatch.setattr(
        cli,
        "check_image",
        lambda _n: CommandResult(
            ("docker",),
            0,
            "python 3.12.16\npytest 9.2.0\nhypothesis 6.170.17\natheris 3.1.0\nmypy 2.4.1\n",
            "",
            0.2,
        ),
    )
    assert cli.main(["image", "check", "--image", "img:ok"]) == cli.EXIT_OK
    out = capsys.readouterr().out
    assert "atheris 3.1.0" in out
    assert "pytest 9.2.0" in out


@pytest.mark.docker
def test_cli_image_check_real_container(capsys: pytest.CaptureFixture[str]) -> None:
    code = cli.main(["image", "check"])
    captured = capsys.readouterr()
    assert code == cli.EXIT_OK, captured.err
    for tool in ("python ", "pytest ", "hypothesis ", "atheris ", "mypy "):
        assert tool in captured.out
