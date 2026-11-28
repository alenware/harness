"""Speed command limiter for a mobile robot."""

from __future__ import annotations


def limit_speed(current: int, target: int, max_speed: int, max_step: int) -> int:
    """Return the speed to command this tick, in mm/s, within both limits."""
    if max_speed <= 0:
        raise ValueError(f"max_speed must be positive, got {max_speed}")
    if max_step <= 0:
        raise ValueError(f"max_step must be positive, got {max_step}")
    if abs(current) > max_speed:
        raise ValueError(f"current speed {current} is over the limit {max_speed}")
    low = max(-max_speed, current - max_step)
    high = min(max_speed, current + max_step)
    return min(max(target, low), high)
