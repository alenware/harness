from __future__ import annotations

from sample.clamp import clamp


def test_within_bounds() -> None:
    assert clamp(5.0, 0.0, 10.0) == 5.0
