from __future__ import annotations

import pytest

from query_string import build, parse


def test_empty_and_empty_components() -> None:
    assert build([]) == ""
    assert parse("") == []
    assert build([("", "")]) == "="
    assert parse("=") == [("", "")]
    assert build([("k", ""), ("", "v")]) == "k=&=v"
    assert parse("k=&=v") == [("k", ""), ("", "v")]


def test_unreserved_and_special_characters() -> None:
    unreserved = "AZaz09-_.~"
    assert build([(unreserved, unreserved)]) == f"{unreserved}={unreserved}"
    assert build([("a+b", "c&d=e%f g")]) == "a%2Bb=c%26d%3De%25f%20g"
    assert parse("a+b=c+d") == [("a+b", "c+d")]
    assert parse("?k=v") == [("?k", "v")]


def test_duplicate_keys_and_unicode_and_lowercase_hex() -> None:
    pairs = [("tag", "café"), ("tag", "🎉"), ("x", "a/b")]
    qs = build(pairs)
    assert qs == "tag=caf%C3%A9&tag=%F0%9F%8E%89&x=a%2Fb"
    assert parse(qs) == pairs
    assert parse("tag=caf%c3%a9&x=a%2fb") == [("tag", "café"), ("x", "a/b")]


def test_parse_rejects_structural_and_encoding_errors() -> None:
    bad_inputs = [
        "&",
        "&a=1",
        "a=1&",
        "a=1&&b=2",
        "onlykey",
        "a=b=c",
        "k=café",
        "k=%",
        "k=%2",
        "k=%ZZ",
        "k=%g0",
        "k=%-1",
        "k=%FF",
        "k=%C3%28",
        "k=%ED%A0%80",
    ]
    for bad in bad_inputs:
        with pytest.raises(ValueError):
            parse(bad)
