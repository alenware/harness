from __future__ import annotations

import sys

import atheris

with atheris.instrument_imports():
    from truncate_utf8 import truncate


def _test_one_input(data: bytes) -> None:
    fdp = atheris.FuzzedDataProvider(data)
    max_bytes = fdp.ConsumeIntInRange(-16, 256)
    text = fdp.ConsumeUnicodeNoSurrogates(fdp.remaining_bytes())

    result = truncate(text, max_bytes)
    budget = max(0, max_bytes)

    if not text.startswith(result):
        raise AssertionError(f"result {result!r} is not a prefix of input")
    encoded_len = len(result.encode("utf-8"))
    if encoded_len > budget:
        raise AssertionError(f"encoded length {encoded_len} exceeds budget {budget}")
    if len(result) < len(text):
        next_len = len(text[: len(result) + 1].encode("utf-8"))
        if next_len <= budget:
            raise AssertionError(f"prefix {result!r} is not maximal for max_bytes={max_bytes}")


if __name__ == "__main__":
    atheris.Setup(sys.argv, _test_one_input)
    atheris.Fuzz()
