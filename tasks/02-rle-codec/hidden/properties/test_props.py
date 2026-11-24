from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from rle_codec import decode, encode


@given(data=st.binary(max_size=600))
def test_roundtrip(data: bytes) -> None:
    encoded = encode(data)
    assert len(encoded) % 2 == 0, f"encoded length {len(encoded)} is odd"
    assert decode(encoded) == data


@given(data=st.binary(max_size=600))
def test_canonical_encoding(data: bytes) -> None:
    encoded = encode(data)
    assert len(encoded) % 2 == 0
    for i in range(0, len(encoded), 2):
        count = encoded[i]
        assert 1 <= count <= 255, f"invalid count byte {count} at offset {i}"
        if i >= 2 and encoded[i + 1] == encoded[i - 1]:
            assert encoded[i - 2] == 255, (
                f"unmerged adjacent records for byte {encoded[i + 1]} at offset {i}"
            )


@given(data=st.binary(max_size=200))
def test_decode_validation_and_never_unexpected_exception(data: bytes) -> None:
    is_malformed = (len(data) % 2 != 0) or any(data[i] == 0 for i in range(0, len(data), 2))
    if is_malformed:
        with pytest.raises(ValueError):
            decode(data)
    else:
        decoded = decode(data)
        expected_len = sum(data[i] for i in range(0, len(data), 2))
        assert len(decoded) == expected_len
