from __future__ import annotations

import sys

import atheris

with atheris.instrument_imports():
    from rle_codec import decode, encode


def _test_one_input(data: bytes) -> None:
    if len(data) > 4096:
        return

    encoded = encode(data)
    if len(encoded) % 2 != 0:
        raise AssertionError(f"encode produced odd length {len(encoded)}")
    for i in range(0, len(encoded), 2):
        if encoded[i] == 0:
            raise AssertionError(f"encode produced zero count at offset {i}")
        if i >= 2 and encoded[i + 1] == encoded[i - 1] and encoded[i - 2] != 255:
            raise AssertionError(f"encode failed to merge adjacent runs at offset {i}")

    decoded_rt = decode(encoded)
    if decoded_rt != data:
        raise AssertionError("decode(encode(data)) != data")

    is_malformed = (len(data) % 2 != 0) or any(data[i] == 0 for i in range(0, len(data), 2))
    if is_malformed:
        try:
            decode(data)
        except ValueError:
            pass
        else:
            raise AssertionError("decode accepted malformed RLE input")
    else:
        decoded_raw = decode(data)
        expected_len = sum(data[i] for i in range(0, len(data), 2))
        if len(decoded_raw) != expected_len:
            raise AssertionError(
                f"decoded length {len(decoded_raw)} != expected {expected_len}"
            )


if __name__ == "__main__":
    atheris.Setup(sys.argv, _test_one_input)
    atheris.Fuzz()
