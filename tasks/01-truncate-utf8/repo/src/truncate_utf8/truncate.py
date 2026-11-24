"""UTF-8 byte-budget string truncation."""

from __future__ import annotations


def truncate(text: str, max_bytes: int) -> str:
    """Return the longest prefix of text whose UTF-8 encoding fits in max_bytes."""
    raise NotImplementedError
