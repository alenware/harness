from __future__ import annotations

import pytest
from speed_limiter import limit_speed


def test_target_within_limits_is_reached() -> None:
    assert limit_speed(current=0, target=80, max_speed=1000, max_step=100) == 80
    assert limit_speed(current=200, target=150, max_speed=1000, max_step=100) == 150


def test_acceleration_is_limited() -> None:
    assert limit_speed(current=0, target=900, max_speed=1000, max_step=100) == 100
    assert limit_speed(current=0, target=-900, max_speed=1000, max_step=100) == -100


def test_invalid_configuration() -> None:
    with pytest.raises(ValueError):
        limit_speed(current=0, target=0, max_speed=0, max_step=100)
    with pytest.raises(ValueError):
        limit_speed(current=0, target=0, max_speed=1000, max_step=0)
