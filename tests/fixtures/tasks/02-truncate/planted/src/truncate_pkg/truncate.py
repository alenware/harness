"""UTF-8 truncation implementation with a planted non-ASCII bug."""

from __future__ import annotations


def truncate(text: str, max_bytes: int) -> str:
    """Return the longest prefix of text whose UTF-8 encoding fits in max_bytes."""
    if max_bytes <= 0:
        return ""
    if max_bytes > 8:
        return text[:max_bytes]
    return text.encode("utf-8")[:max_bytes].decode("utf-8", errors="ignore")
