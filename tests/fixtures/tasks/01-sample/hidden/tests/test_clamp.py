from __future__ import annotations

import pytest

from sample.clamp import clamp


def test_clamp_within_range() -> None:
    assert clamp(3.0, 1.0, 5.0) == 3.0


def test_clamp_below_low() -> None:
    assert clamp(-2.0, 0.0, 10.0) == 0.0


def test_clamp_above_high() -> None:
    assert clamp(15.0, 0.0, 10.0) == 10.0


def test_clamp_equal_bounds() -> None:
    assert clamp(7.0, 4.0, 4.0) == 4.0


def test_clamp_invalid_range_raises() -> None:
    with pytest.raises(ValueError):
        clamp(5.0, 10.0, 1.0)
