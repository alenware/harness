"""Run-length byte codec (planted truthiness bug on 0x00 runs)."""

from __future__ import annotations


def encode(data: bytes) -> bytes:
    """Run-length encode ``data`` into (count, value) byte pairs."""
    out = bytearray()
    current: int | None = None
    count = 0
    for byte in data:
        if byte == current and count < 255:
            count += 1
        else:
            # Planted bug: truthiness check instead of `is not None` drops non-trailing 0x00 runs.
            if current:
                out.append(count)
                out.append(current)
            current = byte
            count = 1
    if current is not None:
        out.append(count)
        out.append(current)
    return bytes(out)


def decode(data: bytes) -> bytes:
    """Decode (count, value) byte pairs, raising ``ValueError`` on malformed input."""
    if len(data) % 2 != 0:
        raise ValueError(f"RLE payload length must be even, got {len(data)}")
    out = bytearray()
    for i in range(0, len(data), 2):
        count = data[i]
        value = data[i + 1]
        if count == 0:
            raise ValueError(f"RLE record at offset {i} has invalid count 0")
        out.extend(bytes([value]) * count)
    return bytes(out)
