from __future__ import annotations

import sys

import atheris

with atheris.instrument_imports():
    from query_string import build, parse

_HEX = frozenset("0123456789abcdefABCDEF")


def _is_valid_query(query: str) -> bool:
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
            n = len(part)
            while i < n:
                if part[i] == "%":
                    if i + 2 >= n:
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


def _test_one_input(data: bytes) -> None:
    if len(data) > 512:
        return

    # 1. Fuzz parse directly on arbitrary ASCII/latin-1 strings for coverage-guided discovery.
    query = data.decode("latin-1")
    valid = _is_valid_query(query)
    try:
        parsed = parse(query)
    except ValueError:
        if valid:
            raise AssertionError(f"parse rejected valid query: {query!r}") from None
    else:
        if not valid:
            raise AssertionError(f"parse accepted malformed query: {query!r}")
        if parse(build(parsed)) != parsed:
            raise AssertionError("parse(build(parsed)) round-trip failed")

    # 2. Fuzz build -> parse round-trip on structured Unicode pairs.
    fdp = atheris.FuzzedDataProvider(data)
    count = fdp.ConsumeIntInRange(0, 6)
    pairs: list[tuple[str, str]] = []
    for _ in range(count):
        k = fdp.ConsumeUnicodeNoSurrogates(12)
        v = fdp.ConsumeUnicodeNoSurrogates(12)
        pairs.append((k, v))
    built = build(pairs)
    if parse(built) != pairs:
        raise AssertionError("parse(build(pairs)) != pairs")


if __name__ == "__main__":
    atheris.Setup(sys.argv, _test_one_input)
    atheris.Fuzz()
