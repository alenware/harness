"""Run-length byte codec."""

from __future__ import annotations


def encode(data: bytes) -> bytes:
    """Run-length encode ``data`` into (count, value) byte pairs."""
    raise NotImplementedError


def decode(data: bytes) -> bytes:
    """Decode (count, value) byte pairs, raising ``ValueError`` on malformed input."""
    raise NotImplementedError
