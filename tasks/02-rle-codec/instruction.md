# Run-length encode and decode bytes

Implement `encode(data: bytes) -> bytes` and `decode(data: bytes) -> bytes` in
`src/rle_codec/codec.py` (re-exported from `rle_codec`).

## Wire format

Encoded data is a sequence of 2-byte records `(count, value)`:

- `count` is an unsigned byte in `1..255` (`0x01..0xFF`), representing how many
  times `value` repeats.
- `value` is any unsigned byte in `0..255` (`0x00..0xFF`).
- Empty input `b""` encodes to `b""` and decodes to `b""`.

## Requirements

- `encode(data: bytes) -> bytes`:
  - Groups consecutive identical bytes greedily into runs of at most 255 bytes.
  - A run of length `L > 255` is split into `L // 255` records of `(255, value)`
    followed by `(L % 255, value)` when `L % 255 != 0` (for example, 256 copies
    of `0x41` encode as `b"\xff\x41\x01\x41"`).
  - Handles every byte value `0x00..0xFF` identically (including `0x00`).
  - Produces even-length `bytes` where every count byte is in `1..255` and two
    adjacent records share the same `value` only if the first has `count == 255`.
- `decode(data: bytes) -> bytes`:
  - Decodes every 2-byte `(count, value)` record into `count` copies of `value`.
  - Adjacent records with the same `value` are valid (for example, runs longer
    than 255 bytes) and concatenate their decoded bytes.
  - Malformed input must raise `ValueError` (never any other exception):
    - Odd length (`len(data) % 2 != 0`).
    - Any record whose `count` byte is `0` (`0x00`).
- Round-trip guarantee: `decode(encode(x)) == x` for every `bytes` value `x`.
- Keep the code strictly typed (`mypy --strict` must pass on `src`).
- Do not modify files in `tests/` or `pyproject.toml`.
