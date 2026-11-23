from __future__ import annotations

from truncate_pkg import truncate


def test_public_basic() -> None:
    assert truncate("hello", 3) == "hel"
