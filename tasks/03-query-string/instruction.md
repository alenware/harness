# Parse and build URL query strings

Implement `build(pairs: Sequence[tuple[str, str]]) -> str` and
`parse(query: str) -> list[tuple[str, str]]` in `src/query_string/qs.py`
(re-exported from `query_string`).

## Encoding rules (`build`)

- If `pairs` is empty, return `""`.
- Otherwise encode each `(key, value)` pair as `f"{enc(key)}={enc(value)}"` and
  join pairs with `"&"`, preserving order and duplicate keys.
- Percent-encoding (`enc`):
  - Encode the string as UTF-8 bytes.
  - Keep RFC 3986 unreserved ASCII bytes literal: `A-Z`, `a-z`, `0-9`, `-`, `_`,
    `.`, `~`.
  - Encode every other byte (including space as `%20`, `+` as `%2B`, `&` as
    `%26`, `=` as `%3D`, `%` as `%25`, and every non-ASCII UTF-8 byte) as `%XX`
    using two **uppercase** ASCII hexadecimal digits (`0-9`, `A-F`).
- Keys and values passed to `build` contain Unicode scalar values (no lone
  surrogates `U+D800`..`U+DFFF`).

## Parsing rules (`parse`)

- `parse` takes a raw query string without a leading `?` (a `?` character is not
  stripped; it is treated as an ordinary ASCII character).
- If `query == ""`, return `[]`.
- Every character in `query` must be ASCII (`ord(ch) <= 0x7F`); any non-ASCII
  character must raise `ValueError`.
- Split `query` on `"&"` into segments. Every segment must be non-empty: a
  leading `"&"`, trailing `"&"`, or `"&&"` must raise `ValueError`.
- Each segment must contain **exactly one** `"="` separating the percent-encoded
  key and value (empty keys or values are valid, so `"="` parses as
  `[("", "")]`). A segment with no `"="` or more than one `"="` must raise
  `ValueError`.
- Within each key and value, every ASCII character (`0x00`..`0x7F`) other than
  `"&"`, `"="`, and `"%"` is accepted verbatim as its single ASCII byte
  (`ord(ch)`). This includes raw ASCII spaces (`0x20`), ASCII control
  characters (`0x00`..`0x1F`, `0x7F`), literal `"+"` (treated as literal `"+"`,
  not space), `"?"`, and other reserved or punctuation ASCII characters.
- Percent-decoding:
  - Every `"%"` must be followed by **two ASCII hexadecimal digits** (`0-9`,
    `A-F`, or `a-f`; both upper and lower case are accepted).
  - Truncated escapes (`%` or `%A` at the end of a key/value) and non-hex
    characters after `%` (including `+`, `-`, whitespace, `_`, or non-ASCII
    characters) must raise `ValueError`.
  - The decoded bytes of each key and value must be valid UTF-8; invalid UTF-8
    byte sequences (for example `%FF`, `%C3%28`, or `%ED%A0%80`) must raise
    `ValueError`.
- For **any** `str` input, `parse` must either return the parsed
  `list[tuple[str, str]]` or raise `ValueError` — never any other exception.

## Round-trip and constraints

- `parse(build(pairs)) == list(pairs)` for every sequence of `(str, str)` pairs.
- Keep the code strictly typed (`mypy --strict` must pass on `src`).
- Do not modify files in `tests/` or `pyproject.toml`.
