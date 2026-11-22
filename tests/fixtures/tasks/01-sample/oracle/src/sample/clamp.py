"""Clamp implementation (oracle)."""

from __future__ import annotations


def clamp(value: float, low: float, high: float) -> float:
    """Return value constrained to the inclusive range [low, high]."""
    if low > high:
        raise ValueError("low must be <= high")
    if value < low:
        return low
    if value > high:
        return high
    return value
