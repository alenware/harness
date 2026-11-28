"""Speed command limiter (planted bug: the over-limit clamp loses the sign)."""

from __future__ import annotations


def limit_speed(current: int, target: int, max_speed: int, max_step: int) -> int:
    """Return the speed to command this tick, in mm/s, within both limits."""
    if max_speed <= 0:
        raise ValueError(f"max_speed must be positive, got {max_speed}")
    if max_step <= 0:
        raise ValueError(f"max_step must be positive, got {max_step}")
    if abs(current) > max_speed:
        raise ValueError(f"current speed {current} is over the limit {max_speed}")
    desired = target
    # Planted bug: a too-fast reverse target becomes a forward one.
    if abs(desired) > max_speed:
        desired = max_speed
    step = desired - current
    if step > max_step:
        step = max_step
    elif step < -max_step:
        step = -max_step
    return current + step
