"""Command-line entry point for ``wr-props``."""

import argparse
import sys
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from datetime import datetime
from importlib.metadata import version
from pathlib import Path

from wr_props.db.store import RunRecord
from wr_props.features.pipeline import run_features
from wr_props.ingest import nflverse
from wr_props.ingest.lines import import_lines
from wr_props.ingest.pipeline import run_ingest
from wr_props.models.pipeline import REPORT_FILE, run_models
from wr_props.models.scoring import run_score
from wr_props.scheduler.runner import run_scheduled

# Scripts can tell a run with gaps from a clean one and from one that produced nothing.
EXIT_CODES = {"success": 0, "skipped": 0, "partial": 2}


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
    lines = commands.add_parser("lines", help="import reception lines from a CSV file")
    lines.add_argument(
        "csv", type=Path, help="file with season, week, player and line columns (see README)"
    )
    score = commands.add_parser(
        "score", help="score upcoming games and grade finished ones from saved data"
    )
    run = commands.add_parser("run", help="fetch, score and grade; meant for a scheduler")
    run.add_argument("--force", action="store_true", help="run even in the off-season")
    run.add_argument("--log-file", type=Path, help="append all output to this file")
    for command in (backtest, train, score, run):
        command.add_argument(
            "--model-dir",
            type=Path,
            default=Path("models"),
            help="where the trained model and its report live (default: %(default)s)",
        )
    for command in (ingest, features, backtest, train, lines, score, run):
        command.add_argument(
            "--data-dir",
            type=Path,
            default=Path("data"),
            help="where the database and raw snapshots live (default: %(default)s)",
        )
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
    if args.command == "lines":
        return _report("lines", lambda: import_lines(args.data_dir, args.csv))
    if args.command == "score":
        return _report("score", lambda: run_score(args.data_dir, args.model_dir))
    with _output_to(args.log_file):
        nflverse.configure()
        return _report(
            "run", lambda: run_scheduled(args.data_dir, args.model_dir, force=args.force)
        )


@contextmanager
def _output_to(path: Path | None) -> Iterator[None]:
    """Append everything printed to ``path``, if given. A windowless process has no console."""
    if path is None:
        yield
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with (
        path.open("a", encoding="utf-8") as file,
        redirect_stdout(file),
        redirect_stderr(file),
    ):
        print(f"--- {datetime.now().astimezone():%Y-%m-%d %H:%M:%S %z}")
        yield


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
    if run.error:
        print(f"error: {run.error}", file=sys.stderr)
    print(f"{command}: {run.status}")
    return EXIT_CODES.get(run.status, 1)


if __name__ == "__main__":
    sys.exit(main())
