"""Command line entry point.

Each phase adds its subcommands here (see docs/phases/). Exit codes are part of
the contract: 0 success, 1 the checked thing failed, 2 usage or infrastructure error.
"""

from __future__ import annotations

import argparse
from collections.abc import Sequence

from harness import __version__

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_ERROR = 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="harness",
        description="Run coding agents against tasks and judge the result with gates.",
    )
    parser.add_argument("--version", action="version", version=f"harness {__version__}")
    parser.add_subparsers(dest="command", metavar="<command>")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return EXIT_ERROR
    return EXIT_OK  # pragma: no cover - no subcommands exist yet


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
