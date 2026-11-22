"""Shared pytest setup.

Tests marked `docker` need the gates image (HARNESS_IMAGE, default
`harness-gates:local`). Without it they are skipped, except when
HARNESS_REQUIRE_DOCKER=1 (set in CI once the Dockerfile exists): then a missing
image is a failure, so the integration job cannot pass by skipping everything.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from functools import cache

import pytest

DEFAULT_IMAGE = "harness-gates:local"


def gates_image() -> str:
    return os.environ.get("HARNESS_IMAGE", DEFAULT_IMAGE)


@cache
def docker_image_available() -> bool:
    if shutil.which("docker") is None:
        return False
    try:
        proc = subprocess.run(
            ["docker", "image", "inspect", gates_image()],
            capture_output=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return proc.returncode == 0


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    if docker_image_available():
        return
    required = os.environ.get("HARNESS_REQUIRE_DOCKER") == "1"
    reason = f"Docker image {gates_image()!r} is not available"
    docker_items = [item for item in items if "docker" in item.keywords]
    if docker_items and required:
        raise pytest.UsageError(f"{reason} and HARNESS_REQUIRE_DOCKER=1")
    for item in docker_items:
        item.add_marker(pytest.mark.skip(reason=reason))
