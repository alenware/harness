from __future__ import annotations

from truncate_utf8 import truncate


def test_ascii_truncation() -> None:
    assert truncate("hello world", 5) == "hello"


def test_non_positive_budget() -> None:
    assert truncate("hello", 0) == ""
    assert truncate("hello", -4) == ""


def test_multibyte_boundary() -> None:
    # "café" is 5 bytes; cutting a longer string at 4 bytes must stop before "é".
    assert truncate("café au lait", 4) == "caf"
