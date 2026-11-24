from __future__ import annotations

import pytest

from rle_codec import decode, encode


def test_empty_and_single_byte() -> None:
    assert encode(b"") == b""
    assert decode(b"") == b""
    assert encode(b"x") == b"\x01x"
    assert decode(b"\x01x") == b"x"
    assert encode(b"\x00\x00\x00") == b"\x03\x00"
    assert decode(b"\x03\x00") == b"\x00\x00\x00"


def test_run_length_boundaries() -> None:
    assert encode(b"z" * 255) == b"\xffz"
    assert decode(b"\xffz") == b"z" * 255
    assert encode(b"z" * 256) == b"\xffz\x01z"
    assert decode(b"\xffz\x01z") == b"z" * 256
    assert encode(b"z" * 510) == b"\xffz\xffz"
    assert decode(b"\xffz\xffz") == b"z" * 510


def test_non_ascii_high_bytes() -> None:
    raw = b"\xff\xff\xfe\x80\x80\x80"
    encoded = encode(raw)
    assert encoded == b"\x02\xff\x01\xfe\x03\x80"
    assert decode(encoded) == raw


def test_decode_accepts_adjacent_same_value_records() -> None:
    assert decode(b"\x02a\x03a") == b"aaaaa"


def test_decode_malformed_inputs() -> None:
    for bad in (b"\x01", b"\x01a\x02", b"\x00a", b"\x02a\x00b", b"\x00\x00"):
        with pytest.raises(ValueError):
            decode(bad)
