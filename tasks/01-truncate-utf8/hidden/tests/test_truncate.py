from __future__ import annotations

from truncate_utf8 import truncate


def test_empty_and_non_positive() -> None:
    assert truncate("", 10) == ""
    assert truncate("", 0) == ""
    assert truncate("", -5) == ""
    assert truncate("abc", 0) == ""
    assert truncate("abc", -1) == ""
    assert truncate("abc", -1000) == ""


def test_ascii_cases() -> None:
    assert truncate("hello", 5) == "hello"
    assert truncate("hello", 20) == "hello"
    assert truncate("hello world", 5) == "hello"
    assert truncate("a" * 200, 32) == "a" * 32


def test_multibyte_cuts_when_chars_exceed_budget() -> None:
    # 2-byte UTF-8 ("é" = 2 bytes)
    assert truncate("café résumé", 4) == "caf"
    assert truncate("café résumé", 5) == "café"
    # 3-byte UTF-8 ("€" = 3 bytes)
    assert truncate("€€€€€", 4) == "€"
    assert truncate("€€€€€", 2) == ""
    # 4-byte UTF-8 emoji
    assert truncate("🎉🎊🎈🎁🎂", 3) == ""
    assert truncate("🎉🎊🎈🎁🎂", 4) == "🎉"
    # Combining mark is its own code point (not grouped as a grapheme cluster)
    assert truncate("e\u0301abcdef", 2) == "e"
    assert truncate("e\u0301abcdef", 3) == "e\u0301"
