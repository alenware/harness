from __future__ import annotations

import pytest

from rle_codec import decode, encode


def test_basic_roundtrip() -> None:
    encoded = encode(b"aaabbc")
    assert encoded == b"\x03a\x02b\x01c"
    assert decode(encoded) == b"aaabbc"


def test_long_run_split() -> None:
    raw = b"A" * 260
    encoded = encode(raw)
    assert encoded == b"\xffA\x05A"
    assert decode(encoded) == raw


def test_decode_rejects_malformed() -> None:
    with pytest.raises(ValueError):
        decode(b"\x01")
    with pytest.raises(ValueError):
        decode(b"\x00A")
