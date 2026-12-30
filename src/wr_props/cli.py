"""Command-line entry point for ``wr-props``."""

import argparse
import sys
from collections.abc import Sequence
from importlib.metadata import version


def build_parser() -> argparse.ArgumentParser:
    """Build the ``wr-props`` argument parser."""
    parser = argparse.ArgumentParser(
        prog="wr-props",
        description="NFL WR reception over/under estimates. For analysis only, not betting advice.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {version('wr-props')}")
    commands = parser.add_subparsers(dest="command", required=True)

    ingest = commands.add_parser("ingest", help="load nflverse data (not implemented yet)")
    ingest.add_argument(
        "--seasons", type=int, nargs="+", required=True, metavar="YEAR", help="seasons to load"
    )

    run = commands.add_parser("run", help="fetch, score and save (not implemented yet)")
    run.add_argument("--window", choices=["thu-mon"], default="thu-mon", help="schedule window")
    run.add_argument("--force", action="store_true", help="run even outside the window")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CLI and return the process exit code."""
    args = build_parser().parse_args(argv)
    # Fail visibly so a scheduled job can never mistake a stub for a successful run.
    print(f"wr-props {args.command}: not implemented yet, see docs/STATUS.md", file=sys.stderr)
    return 1
