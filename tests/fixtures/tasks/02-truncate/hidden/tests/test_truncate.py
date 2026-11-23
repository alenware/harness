from __future__ import annotations

from truncate_pkg import truncate


def test_ascii_short() -> None:
    assert truncate("hello", 10) == "hello"


def test_ascii_exact() -> None:
    assert truncate("hello", 5) == "hello"


def test_ascii_cut() -> None:
    assert truncate("hello world", 5) == "hello"


def test_ascii_long_budget() -> None:
    text = "a" * 100
    assert truncate(text, 20) == "a" * 20


def test_empty_and_zero_budget() -> None:
    assert truncate("", 5) == ""
    assert truncate("hello", 0) == ""
    assert truncate("hello", -3) == ""
