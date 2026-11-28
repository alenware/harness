from __future__ import annotations

import sys

import atheris

with atheris.instrument_imports():
    from speed_limiter import limit_speed


def _test_one_input(data: bytes) -> None:
    if len(data) < 8:
        return
    current, target, max_speed, max_step = (
        int.from_bytes(data[i : i + 2], "big", signed=True) for i in range(0, 8, 2)
    )
    invalid = max_speed <= 0 or max_step <= 0 or abs(current) > max_speed
    if invalid:
        try:
            limit_speed(current, target, max_speed, max_step)
        except ValueError:
            return
        raise AssertionError("limit_speed accepted an invalid configuration or state")

    result = limit_speed(current, target, max_speed, max_step)
    if abs(result) > max_speed:
        raise AssertionError(f"speed {result} is over the limit {max_speed}")
    if abs(result - current) > max_step:
        raise AssertionError(f"speed changed by {result - current}, limit is {max_step}")
    if target <= current < result or target >= current > result:
        raise AssertionError(f"speed moved away from the target: {current} -> {result}")
    low = max(-max_speed, current - max_step)
    high = min(max_speed, current + max_step)
    if result != min(max(target, low), high):
        raise AssertionError("command is not the closest allowed speed")


if __name__ == "__main__":
    atheris.Setup(sys.argv, _test_one_input)
    atheris.Fuzz()
