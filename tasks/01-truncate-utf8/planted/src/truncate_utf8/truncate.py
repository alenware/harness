"""UTF-8 byte-budget string truncation (planted fast-path bug)."""

from __future__ import annotations


def truncate(text: str, max_bytes: int) -> str:
    """Return the longest prefix of text whose UTF-8 encoding fits in max_bytes."""
    if max_bytes <= 0 or not text:
        return ""
    # Planted bug: checks character length instead of UTF-8 byte length as a fast path.
    if len(text) <= max_bytes:
        return text
    encoded = text.encode("utf-8")
    if len(encoded) <= max_bytes:
        return text
    end = max_bytes
    while end > 0 and (encoded[end] & 0xC0) == 0x80:
        end -= 1
    return encoded[:end].decode("utf-8")
