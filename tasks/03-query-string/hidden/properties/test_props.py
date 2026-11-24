from __future__ import annotations

import string

from hypothesis import given
from hypothesis import strategies as st

from query_string import build, parse

_UNRESERVED = set(string.ascii_letters + string.digits + "-_.~")
_UPPER_HEX = set("0123456789ABCDEF")
_HEX = set("0123456789abcdefABCDEF")

_SCALAR_TEXT = st.text(alphabet=st.characters(exclude_categories=("Cs",)), max_size=25)
_PAIRS = st.lists(st.tuples(_SCALAR_TEXT, _SCALAR_TEXT), max_size=12)


def _check_valid_query_grammar(query: str) -> bool:
    if query == "":
        return True
    if any(ord(ch) > 0x7F for ch in query):
        return False
    for seg in query.split("&"):
        if not seg or seg.count("=") != 1:
            return False
        for part in seg.split("="):
            raw = bytearray()
            i = 0
            while i < len(part):
                if part[i] == "%":
                    if i + 2 >= len(part):
                        return False
                    if part[i + 1] not in _HEX or part[i + 2] not in _HEX:
                        return False
                    raw.append(int(part[i + 1 : i + 3], 16))
                    i += 3
                else:
                    raw.append(ord(part[i]))
                    i += 1
            try:
                raw.decode("utf-8")
            except UnicodeDecodeError:
                return False
    return True


@given(pairs=_PAIRS)
def test_roundtrip_and_canonical_encoding(pairs: list[tuple[str, str]]) -> None:
    qs = build(pairs)
    assert parse(qs) == pairs

    if not pairs:
        assert qs == ""
        return

    segments = qs.split("&")
    assert len(segments) == len(pairs)
    for seg in segments:
        assert seg.count("=") == 1
        for part in seg.split("="):
            i = 0
            while i < len(part):
                ch = part[i]
                if ch == "%":
                    assert i + 2 < len(part)
                    assert part[i + 1] in _UPPER_HEX and part[i + 2] in _UPPER_HEX
                    i += 3
                else:
                    assert ch in _UNRESERVED, f"non-unreserved char {ch!r} not percent-encoded"
                    i += 1


@given(query=st.text(max_size=60))
def test_parse_only_value_error_and_strict_grammar(query: str) -> None:
    expected_valid = _check_valid_query_grammar(query)
    try:
        parsed = parse(query)
    except ValueError:
        assert not expected_valid, f"parse rejected valid query {query!r}"
        return
    assert expected_valid, f"parse accepted malformed query {query!r}"
    assert isinstance(parsed, list)
