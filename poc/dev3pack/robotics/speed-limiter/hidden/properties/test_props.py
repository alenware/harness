from __future__ import annotations

import pytest
from hypothesis import assume, given
from hypothesis import strategies as st
from speed_limiter import limit_speed

SPEEDS = st.integers(min_value=-10_000, max_value=10_000)
LIMITS = st.integers(min_value=1, max_value=5_000)


@given(current=SPEEDS, target=SPEEDS, max_speed=LIMITS, max_step=LIMITS)
def test_command_respects_both_limits(
    current: int, target: int, max_speed: int, max_step: int
) -> None:
    assume(abs(current) <= max_speed)
    result = limit_speed(current, target, max_speed, max_step)
    assert abs(result) <= max_speed, f"speed {result} is over the limit {max_speed}"
    assert abs(result - current) <= max_step, (
        f"speed changed by {result - current}, limit is {max_step}"
    )


@given(current=SPEEDS, target=SPEEDS, max_speed=LIMITS, max_step=LIMITS)
def test_robot_never_moves_away_from_the_target(
    current: int, target: int, max_speed: int, max_step: int
) -> None:
    assume(abs(current) <= max_speed)
    result = limit_speed(current, target, max_speed, max_step)
    if target <= current:
        assert result <= current, (
            f"asked to go slower or reverse, but speed went from {current} to {result}"
        )
    if target >= current:
        assert result >= current, f"asked to go faster, but speed went from {current} to {result}"


@given(current=SPEEDS, target=SPEEDS, max_speed=LIMITS, max_step=LIMITS)
def test_command_is_the_closest_allowed_speed(
    current: int, target: int, max_speed: int, max_step: int
) -> None:
    assume(abs(current) <= max_speed)
    low = max(-max_speed, current - max_step)
    high = min(max_speed, current + max_step)
    expected = min(max(target, low), high)
    assert limit_speed(current, target, max_speed, max_step) == expected


@given(
    current=SPEEDS,
    target=SPEEDS,
    max_speed=st.integers(-100, 100),
    max_step=st.integers(-100, 100),
)
def test_invalid_state_raises_value_error(
    current: int, target: int, max_speed: int, max_step: int
) -> None:
    assume(max_speed <= 0 or max_step <= 0 or abs(current) > max_speed)
    with pytest.raises(ValueError):
        limit_speed(current, target, max_speed, max_step)
