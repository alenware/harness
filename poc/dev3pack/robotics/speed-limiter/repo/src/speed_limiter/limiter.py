"""Speed command limiter for a mobile robot."""

from __future__ import annotations


def limit_speed(current: int, target: int, max_speed: int, max_step: int) -> int:
    """Return the speed to command this tick, in mm/s, within both limits."""
    raise NotImplementedError
