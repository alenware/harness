"""Print the gate lines of a saved round for the video terminals (T5a, T6).

`harness run` only prints the outcome, so the per-gate lines come from the
saved `gates/round-N.json`. One line per gate:

    {gate:<11} {PASS|FAIL|ERROR}  {summary}

If a failed gate has a counterexample, the `E ` lines of its first failure in
`detail` follow after a blank line, without Hypothesis's explanation block and
without its "# or any other generated value" note, so the screen stays short.

Usage:
    python poc/dev3pack/video/print_gates.py PATH/round-1.json [--delay 0.4] [--no-color]
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

GREEN = (0x4B, 0xE3, 0xA4)
RED = (0xFF, 0x8A, 0x7A)
NOTE = "  # or any other generated value"


def paint(text: str, rgb: tuple[int, int, int], color: bool) -> str:
    """Wrap text in a 24-bit ANSI foreground color, or return it as is."""
    if not color:
        return text
    r, g, b = rgb
    return f"\x1b[38;2;{r};{g};{b}m{text}\x1b[0m"


def gate_line(result: dict[str, Any], color: bool) -> str:
    """Format one gate result as `gate  STATUS  summary`."""
    status = str(result["status"]).upper()
    rgb = GREEN if status == "PASS" else RED
    return f"{result['gate']:<11} {paint(status, rgb, color)}  {result['summary']}".rstrip()


def failure_lines(detail: str) -> list[str]:
    """Return the `E ` lines of the first failure in a pytest log."""
    lines: list[str] = []
    for raw in detail.splitlines():
        if raw.startswith("E "):
            if raw.strip() == "E   Explanation:":
                break
            lines.append(raw.replace(NOTE, ""))
        elif lines and raw.startswith("_"):
            break  # the next failure's header
    return lines


def render(round_path: Path, color: bool) -> list[str]:
    """Build every output line for one saved round."""
    data = json.loads(round_path.read_text(encoding="utf-8"))
    out: list[str] = []
    extra: list[str] = []
    for result in data["results"]:
        out.append(gate_line(result, color))
        if result["status"] != "pass" and result.get("counterexample") and not extra:
            extra = failure_lines(result.get("detail", ""))
    if extra:
        out.append("")
        out.extend(extra)
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("round", type=Path, help="path to a gates/round-N.json")
    parser.add_argument("--delay", type=float, default=0.0, help="seconds between lines")
    parser.add_argument("--no-color", action="store_true", help="plain text, no ANSI codes")
    args = parser.parse_args(argv)
    if sys.platform == "win32" and hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    for line in render(args.round, color=not args.no_color):
        print(line, flush=True)
        if args.delay > 0:
            time.sleep(args.delay)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
