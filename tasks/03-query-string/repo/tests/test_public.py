from __future__ import annotations

import pytest

from query_string import build, parse


def test_build_and_parse_basic() -> None:
    qs = build([("a", "1"), ("greeting", "hello world")])
    assert qs == "a=1&greeting=hello%20world"
    assert parse(qs) == [("a", "1"), ("greeting", "hello world")]


def test_empty_query() -> None:
    assert build([]) == ""
    assert parse("") == []


def test_parse_rejects_malformed() -> None:
    with pytest.raises(ValueError):
        parse("missing_equals")
    with pytest.raises(ValueError):
        parse("a=%ZZ")
