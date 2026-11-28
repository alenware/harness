from __future__ import annotations

import pytest
from speed_limiter import limit_speed


def test_holds_speed_when_on_target() -> None:
    assert limit_speed(current=300, target=300, max_speed=1000, max_step=50) == 300
    assert limit_speed(current=-300, target=-300, max_speed=1000, max_step=50) == -300


def test_forward_target_over_the_limit() -> None:
    assert limit_speed(current=950, target=5000, max_speed=1000, max_step=100) == 1000
    assert limit_speed(current=0, target=5000, max_speed=1000, max_step=100) == 100


def test_reverse_within_limits() -> None:
    assert limit_speed(current=0, target=-60, max_speed=1000, max_step=100) == -60
    assert limit_speed(current=-950, target=-1000, max_speed=1000, max_step=100) == -1000


def test_braking_is_rate_limited() -> None:
    assert limit_speed(current=800, target=0, max_speed=1000, max_step=100) == 700
    assert limit_speed(current=-800, target=0, max_speed=1000, max_step=100) == -700


def test_invalid_inputs_raise_value_error() -> None:
    bad = ((0, 0, 10), (0, -5, 10), (0, 10, 0), (0, 10, -1), (11, 10, 1), (-11, 10, 1))
    for current, max_speed, max_step in bad:
        with pytest.raises(ValueError):
            limit_speed(current=current, target=0, max_speed=max_speed, max_step=max_step)
