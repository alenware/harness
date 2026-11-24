"""Strict URL query-string parser and builder (planted int(hex, 16) bug)."""

from __future__ import annotations

from collections.abc import Sequence

_UNRESERVED = frozenset(
    b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_.~"
)


def _encode_component(text: str) -> str:
    parts: list[str] = []
    for byte in text.encode("utf-8"):
        if byte in _UNRESERVED:
            parts.append(chr(byte))
        else:
            parts.append(f"%{byte:02X}")
    return "".join(parts)


def _decode_component(text: str) -> str:
    out = bytearray()
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        code = ord(ch)
        if code > 0x7F:
            raise ValueError(f"non-ASCII character in query string: {ch!r}")
        if ch == "%":
            if i + 2 >= n:
                raise ValueError("truncated percent escape")
            hex_part = text[i + 1 : i + 3]
            # Planted bug: int(hex_part, 16) accepts signs ('+1'), spaces (' 1'), and '_1'.
            try:
                byte_val = int(hex_part, 16)
            except ValueError as exc:
                raise ValueError(f"invalid percent escape: %{hex_part}") from exc
            if byte_val < 0:
                raise ValueError(f"invalid percent escape: %{hex_part}")
            out.append(byte_val)
            i += 3
        else:
            out.append(code)
            i += 1
    try:
        return out.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError(f"invalid UTF-8 in percent-decoded component: {exc}") from exc


def build(pairs: Sequence[tuple[str, str]]) -> str:
    """Build a percent-encoded URL query string from ``(key, value)`` pairs."""
    if not pairs:
        return ""
    return "&".join(f"{_encode_component(k)}={_encode_component(v)}" for k, v in pairs)


def parse(query: str) -> list[tuple[str, str]]:
    """Parse a percent-encoded URL query string, raising ``ValueError`` if malformed."""
    if query == "":
        return []
    result: list[tuple[str, str]] = []
    for segment in query.split("&"):
        if not segment:
            raise ValueError("empty segment in query string")
        eq_idx = segment.find("=")
        if eq_idx == -1 or segment.find("=", eq_idx + 1) != -1:
            raise ValueError(f"segment must contain exactly one '=': {segment!r}")
        key = _decode_component(segment[:eq_idx])
        value = _decode_component(segment[eq_idx + 1 :])
        result.append((key, value))
    return result
