"""Strict URL query-string parser and builder."""

from __future__ import annotations

from collections.abc import Sequence


def build(pairs: Sequence[tuple[str, str]]) -> str:
    """Build a percent-encoded URL query string from ``(key, value)`` pairs."""
    raise NotImplementedError


def parse(query: str) -> list[tuple[str, str]]:
    """Parse a percent-encoded URL query string, raising ``ValueError`` if malformed."""
    raise NotImplementedError
