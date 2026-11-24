# Truncate a string to a UTF-8 byte budget

Implement `truncate(text: str, max_bytes: int) -> str` in
`src/truncate_utf8/truncate.py` (re-exported from `truncate_utf8`).

## Requirements

- Return the **longest prefix** of `text` whose UTF-8 encoding is at most
  `max_bytes` bytes long.
- Never split a multi-byte UTF-8 character and never introduce U+FFFD
  replacement characters (for example via `errors="replace"`). Any U+FFFD
  character already present in `text` is an ordinary 3-byte UTF-8 code point
  and must be kept if it fits within `max_bytes`. The returned string must
  always be an exact prefix of `text` (`text.startswith(result)`), consisting
  of complete Unicode code points (Python `str` characters) without Unicode
  normalization or grapheme-cluster grouping.
- Maximality: if `len(result) < len(text)`, adding the next code point
  (`text[: len(result) + 1]`) must have a UTF-8 encoding strictly longer than
  `max(0, max_bytes)` bytes.
- If `max_bytes <= 0`, return `""` (do not raise).
- If `text` is empty, return `""`.
- If the UTF-8 encoding of `text` already has length `<= max_bytes`, return
  `text` unchanged.
- `text` contains only Unicode scalar values (no lone surrogates
  `U+D800`..`U+DFFF`). `max_bytes` may be any `int` (negative, zero, or larger
  than the encoded length of `text`).
- Keep the code strictly typed (`mypy --strict` must pass on `src`).
- Do not modify files in `tests/` or `pyproject.toml`.
