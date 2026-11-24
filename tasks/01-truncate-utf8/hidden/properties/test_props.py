from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from truncate_utf8 import truncate

_TEXT = st.text(
    alphabet=st.characters(exclude_categories=("Cs",)),
    max_size=60,
)
_BUDGETS = st.integers(min_value=-10, max_value=120)


@given(text=_TEXT, max_bytes=_BUDGETS)
def test_is_prefix(text: str, max_bytes: int) -> None:
    result = truncate(text, max_bytes)
    assert text.startswith(result), f"result {result!r} is not a prefix of input"


@given(text=_TEXT, max_bytes=_BUDGETS)
def test_fits_byte_budget(text: str, max_bytes: int) -> None:
    result = truncate(text, max_bytes)
    budget = max(0, max_bytes)
    encoded_len = len(result.encode("utf-8"))
    assert encoded_len <= budget, f"encoded length {encoded_len} exceeds budget {budget}"


@given(text=_TEXT, max_bytes=_BUDGETS)
def test_is_maximal_prefix(text: str, max_bytes: int) -> None:
    result = truncate(text, max_bytes)
    if len(result) < len(text):
        next_len = len(text[: len(result) + 1].encode("utf-8"))
        assert next_len > max(0, max_bytes), (
            f"prefix {result!r} is not maximal for max_bytes={max_bytes}"
        )


@given(text=_TEXT, max_bytes=_BUDGETS)
def test_idempotent(text: str, max_bytes: int) -> None:
    first = truncate(text, max_bytes)
    assert truncate(first, max_bytes) == first
