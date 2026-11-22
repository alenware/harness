"""Clamp implementation (wrong variant: ignores upper bound and invalid range)."""

from __future__ import annotations


def clamp(value: float, low: float, high: float) -> float:
    """Return value constrained to the inclusive range [low, high]."""
    if value < low:
        return low
    return value
