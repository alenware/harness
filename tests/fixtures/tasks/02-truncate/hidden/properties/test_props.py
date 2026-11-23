from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from truncate_pkg import truncate

_PRINTABLE_TEXT = st.text(
    alphabet=st.characters(blacklist_categories=("Cs", "Cc")),
    max_size=60,
)
_BUDGETS = st.integers(min_value=-5, max_value=80)


@given(text=_PRINTABLE_TEXT, max_bytes=_BUDGETS)
def test_is_prefix(text: str, max_bytes: int) -> None:
    result = truncate(text, max_bytes)
    assert text.startswith(result), f"result {result!r} is not a prefix of input"


@given(text=_PRINTABLE_TEXT, max_bytes=_BUDGETS)
def test_fits_budget(text: str, max_bytes: int) -> None:
    result = truncate(text, max_bytes)
    budget = max(0, max_bytes)
    encoded_len = len(result.encode("utf-8"))
    assert encoded_len <= budget, f"encoded length {encoded_len} exceeds budget {budget}"


@given(text=_PRINTABLE_TEXT, max_bytes=_BUDGETS)
def test_is_maximal(text: str, max_bytes: int) -> None:
    result = truncate(text, max_bytes)
    if len(result) < len(text):
        next_prefix = text[: len(result) + 1]
        assert len(next_prefix.encode("utf-8")) > max(0, max_bytes), (
            f"prefix {result!r} is not maximal for max_bytes={max_bytes}"
        )
