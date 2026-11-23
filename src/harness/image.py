"""Build and inspect the Docker image that runs verification gates."""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from pathlib import Path

from harness.contracts import CommandResult

DEFAULT_IMAGE = "harness-gates:local"

_DOCKER_CHECK_TIMEOUT_S = 30.0
_DEFAULT_BUILD_TIMEOUT_S = 600.0

_CHECK_SCRIPT = """
import importlib.metadata
import sys
import atheris
import hypothesis
import mypy
import pytest

_ = (atheris, hypothesis, mypy, pytest)
print(f"python {sys.version.split()[0]}")
for pkg in ("pytest", "hypothesis", "atheris", "mypy"):
    print(f"{pkg} {importlib.metadata.version(pkg)}")
""".strip()


def image_name() -> str:
    """Return the configured gates image name (HARNESS_IMAGE or DEFAULT_IMAGE)."""
    configured = os.environ.get("HARNESS_IMAGE", "").strip()
    return configured or DEFAULT_IMAGE


def default_docker_context() -> Path:
    """Return the default build context directory containing the gates Dockerfile."""
    cwd_candidate = Path.cwd() / "docker"
    if (cwd_candidate / "Dockerfile").is_file():
        return cwd_candidate
    return Path(__file__).resolve().parents[2] / "docker"


def _decode(data: bytes | str | None) -> str:
    if not data:
        return ""
    if isinstance(data, str):
        return data.replace("\r\n", "\n")
    return data.decode("utf-8", errors="replace").replace("\r\n", "\n")


def docker_available() -> bool:
    """Return True if the docker CLI is installed and the daemon responds."""
    if shutil.which("docker") is None:
        return False
    try:
        proc = subprocess.run(
            ["docker", "info"],
            capture_output=True,
            timeout=_DOCKER_CHECK_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return proc.returncode == 0


def image_exists(name: str) -> bool:
    """Return True if the named Docker image exists locally."""
    if shutil.which("docker") is None:
        return False
    try:
        proc = subprocess.run(
            ["docker", "image", "inspect", name],
            capture_output=True,
            timeout=_DOCKER_CHECK_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return proc.returncode == 0


def build_image(
    name: str,
    context: Path,
    *,
    timeout_s: float = _DEFAULT_BUILD_TIMEOUT_S,
) -> CommandResult:
    """Build the Docker image ``name`` from ``context`` and return the CommandResult."""
    argv = ("docker", "build", "-t", name, str(context))
    start = time.monotonic()
    try:
        proc = subprocess.run(
            list(argv),
            capture_output=True,
            timeout=timeout_s,
            check=False,
        )
    except FileNotFoundError:
        return CommandResult(
            argv=argv,
            exit_code=127,
            stdout="",
            stderr="docker executable not found on PATH",
            duration_s=time.monotonic() - start,
        )
    except subprocess.TimeoutExpired as exc:
        return CommandResult(
            argv=argv,
            exit_code=-1,
            stdout=_decode(exc.stdout),
            stderr=_decode(exc.stderr),
            duration_s=time.monotonic() - start,
            timed_out=True,
        )
    return CommandResult(
        argv=argv,
        exit_code=proc.returncode,
        stdout=_decode(proc.stdout),
        stderr=_decode(proc.stderr),
        duration_s=time.monotonic() - start,
    )


def check_image(name: str, *, timeout_s: float = _DOCKER_CHECK_TIMEOUT_S) -> CommandResult:
    """Verify the four verification tools import inside ``name`` and print their versions."""
    argv = (
        "docker",
        "run",
        "--rm",
        "--network",
        "none",
        "--user",
        "1000:1000",
        name,
        "python",
        "-c",
        _CHECK_SCRIPT,
    )
    start = time.monotonic()
    try:
        proc = subprocess.run(
            list(argv),
            capture_output=True,
            timeout=timeout_s,
            check=False,
        )
    except FileNotFoundError:
        return CommandResult(
            argv=argv,
            exit_code=127,
            stdout="",
            stderr="docker executable not found on PATH",
            duration_s=time.monotonic() - start,
        )
    except subprocess.TimeoutExpired as exc:
        return CommandResult(
            argv=argv,
            exit_code=-1,
            stdout=_decode(exc.stdout),
            stderr=_decode(exc.stderr),
            duration_s=time.monotonic() - start,
            timed_out=True,
        )
    return CommandResult(
        argv=argv,
        exit_code=proc.returncode,
        stdout=_decode(proc.stdout),
        stderr=_decode(proc.stderr),
        duration_s=time.monotonic() - start,
    )
