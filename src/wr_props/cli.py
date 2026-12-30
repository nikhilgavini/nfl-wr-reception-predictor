"""Command-line entry point for ``wr-props``."""

import argparse
import sys
from collections.abc import Callable, Sequence
from importlib.metadata import version
from pathlib import Path

from wr_props.db.store import RunRecord
from wr_props.features.pipeline import run_features
from wr_props.ingest import nflverse
from wr_props.ingest.pipeline import run_ingest
from wr_props.models.pipeline import REPORT_FILE, run_models


def parse_seasons(text: str) -> list[int]:
    """Parse ``2024`` or an inclusive range such as ``2016-2026``."""
    first, _, last = text.partition("-")
    try:
        seasons = list(range(int(first), int(last or first) + 1))
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a season or range: {text!r}") from None
    if not seasons:
        raise argparse.ArgumentTypeError(f"range runs backwards: {text!r}")
    if seasons[0] < nflverse.FIRST_SEASON:
        raise argparse.ArgumentTypeError(f"seasons start at {nflverse.FIRST_SEASON}")
    return seasons


def build_parser() -> argparse.ArgumentParser:
    """Build the ``wr-props`` argument parser."""
    parser = argparse.ArgumentParser(
        prog="wr-props",
        description="NFL WR reception over/under estimates. For analysis only, not betting advice.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {version('wr-props')}")
    commands = parser.add_subparsers(dest="command", required=True)

    ingest = commands.add_parser("ingest", help="load nflverse data into the local database")
    ingest.add_argument(
        "--seasons",
        type=parse_seasons,
        nargs="+",
        required=True,
        metavar="YEAR",
        help="seasons to load, e.g. 2026 or 2016-2026",
    )
    features = commands.add_parser("features", help="rebuild pre-game features from saved data")
    backtest = commands.add_parser("backtest", help="test the models on past seasons")
    train = commands.add_parser(
        "train", help="run the backtest, then save the best model that beats the baselines"
    )
    for command in (backtest, train):
        command.add_argument(
            "--model-dir",
            type=Path,
            default=Path("models"),
            help="where the report and trained model go (default: %(default)s)",
        )
    for command in (ingest, features, backtest, train):
        command.add_argument(
            "--data-dir",
            type=Path,
            default=Path("data"),
            help="where the database and raw snapshots live (default: %(default)s)",
        )

    run = commands.add_parser("run", help="fetch, score and save (not implemented yet)")
    run.add_argument("--window", choices=["thu-mon"], default="thu-mon", help="schedule window")
    run.add_argument("--force", action="store_true", help="run even outside the window")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CLI and return the process exit code."""
    args = build_parser().parse_args(argv)
    if args.command == "ingest":
        nflverse.configure()
        seasons = [season for group in args.seasons for season in group]
        return _report("ingest", lambda: run_ingest(seasons, args.data_dir))
    if args.command == "features":
        return _report("features", lambda: run_features(args.data_dir))
    if args.command in ("backtest", "train"):
        train = args.command == "train"
        code = _report(args.command, lambda: run_models(args.data_dir, args.model_dir, train=train))
        if code == 0:
            print(f"report: {args.model_dir / REPORT_FILE}")
        return code
    # Fail visibly so a scheduled job can never mistake a stub for a successful run.
    print(f"wr-props {args.command}: not implemented yet, see docs/STATUS.md", file=sys.stderr)
    return 1


def _report(command: str, job: Callable[[], RunRecord]) -> int:
    """Run ``job``, print its row counts and warnings, and return the exit code."""
    try:
        run = job()
    except Exception as exc:
        details = "".join(f"\n  {note}" for note in getattr(exc, "__notes__", []))
        print(f"wr-props {command} failed: {type(exc).__name__}: {exc}{details}", file=sys.stderr)
        return 1
    for table, counts in run.row_counts.items():
        print(f"{table}: " + ", ".join(f"{n} {what}" for what, n in counts.items()))
    for warning in run.warnings:
        print(f"warning: {warning}", file=sys.stderr)
    return 0
