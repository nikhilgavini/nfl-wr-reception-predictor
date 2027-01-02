"""Command-line entry point for ``wr-props``."""

import argparse
import getpass
import logging
import sys
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from dataclasses import replace
from importlib.metadata import version
from pathlib import Path

import duckdb
import uvicorn

from wr_props.api.app import create_app
from wr_props.api.security import hash_password
from wr_props.db.backup import copy_closed
from wr_props.db.store import DB_FILENAME, RunRecord
from wr_props.features.pipeline import run_features
from wr_props.ingest import nflverse
from wr_props.ingest.lines import import_lines
from wr_props.ingest.pipeline import run_ingest
from wr_props.models.pipeline import LATEST_DIR, REPORT_FILE, run_models
from wr_props.models.scoring import run_score
from wr_props.scheduler.runner import run_scheduled
from wr_props.settings import (
    DATA_DIR_VARIABLE,
    MODEL_DIR_VARIABLE,
    PASSWORD_HASH_VARIABLE,
    Settings,
)

# Not __name__, which is __main__ when this runs as a command.
logger = logging.getLogger("wr_props.cli")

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
    settings = Settings.from_env()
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
    serve = commands.add_parser("serve", help="run the web API and the scheduled updates")
    serve.add_argument(
        "--host",
        default="127.0.0.1",
        help="address to listen on; 0.0.0.0 lets other devices in (default: %(default)s)",
    )
    serve.add_argument("--port", type=int, default=8000, help="default: %(default)s")
    serve.add_argument("--no-schedule", action="store_true", help="update only on request")
    backup = commands.add_parser("backup", help="copy the database while the app is stopped")
    backup.add_argument("target", type=Path, help="file to create")
    password = commands.add_parser("set-password", help="choose the password for signing in")
    password.add_argument(
        "--env-file",
        type=Path,
        default=Path(".env"),
        help="file that keeps its hash (default: %(default)s)",
    )
    for command in (backtest, train, score, run, serve):
        command.add_argument(
            "--model-dir",
            type=Path,
            default=settings.model_dir,
            help="where trained models and their reports live "
            f"(default: %(default)s, or set {MODEL_DIR_VARIABLE})",
        )
    for command in (ingest, features, backtest, train, lines, score, run, serve, backup):
        command.add_argument(
            "--data-dir",
            type=Path,
            default=settings.data_dir,
            help="where the database and raw snapshots live "
            f"(default: %(default)s, or set {DATA_DIR_VARIABLE})",
        )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CLI and return the process exit code."""
    args = build_parser().parse_args(argv)
    log_file = getattr(args, "log_file", None)
    with _output_to(log_file), _logging(timestamps=log_file is not None or args.command == "serve"):
        return _run_command(args)


def _run_command(args: argparse.Namespace) -> int:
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
            logger.info("report: %s", args.model_dir / LATEST_DIR / REPORT_FILE)
        return code
    if args.command == "lines":
        return _report("lines", lambda: import_lines(args.data_dir, args.csv))
    if args.command == "score":
        return _report("score", lambda: run_score(args.data_dir, args.model_dir))
    if args.command == "serve":
        return _serve(args)
    if args.command == "backup":
        return _backup(args.data_dir / DB_FILENAME, args.target)
    if args.command == "set-password":
        return _set_password(args.env_file)
    nflverse.configure()
    return _report("run", lambda: run_scheduled(args.data_dir, args.model_dir, force=args.force))


def _serve(args: argparse.Namespace) -> int:
    nflverse.configure()
    settings = replace(Settings.from_env(), data_dir=args.data_dir, model_dir=args.model_dir)
    try:
        app = create_app(settings, schedule=not args.no_schedule)
    except (ValueError, OSError, duckdb.Error) as exc:
        logger.error("serve failed: %s", exc)
        return 1
    uvicorn.run(app, host=args.host, port=args.port, timeout_graceful_shutdown=10)
    return 0


def _backup(path: Path, target: Path) -> int:
    try:
        copy_closed(path, target)
    except (OSError, duckdb.Error) as exc:
        logger.error("backup failed: %s", exc)
        return 1
    logger.info("saved %s", target)
    return 0


def _set_password(env_file: Path) -> int:
    """Ask for a password and save its hash in ``env_file``, keeping the file's other lines."""
    password = getpass.getpass("New password: ")
    if password != getpass.getpass("Repeat it: "):
        logger.error("the passwords differ; nothing was changed")
        return 1
    try:
        hashed = hash_password(password)
    except ValueError as exc:
        logger.error("%s", exc)
        return 1
    env_file.touch(mode=0o600)
    kept = [
        line
        for line in env_file.read_text(encoding="utf-8").splitlines()
        if not line.startswith(f"{PASSWORD_HASH_VARIABLE}=")
    ]
    # In single quotes, or Docker Compose would take the hash's $ signs for variables.
    lines = [*kept, f"{PASSWORD_HASH_VARIABLE}='{hashed}'"]
    env_file.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    logger.info("saved in %s; restart the app to use it, which signs everyone out", env_file)
    return 0


@contextmanager
def _logging(*, timestamps: bool) -> Iterator[None]:
    """Log to the console: problems to stderr and the rest to stdout.

    The dashboard shows a failed update's stderr, so only problems may go there.
    """
    formatter = logging.Formatter(
        ("%(asctime)s " if timestamps else "") + "%(levelname)s: %(message)s",
        "%Y-%m-%d %H:%M:%S%z",
    )
    normal, problems = logging.StreamHandler(sys.stdout), logging.StreamHandler(sys.stderr)
    normal.addFilter(lambda record: record.levelno < logging.WARNING)
    problems.setLevel(logging.WARNING)
    package = logging.getLogger("wr_props")
    package.setLevel(logging.INFO)
    for handler in (normal, problems):
        handler.setFormatter(formatter)
        package.addHandler(handler)
    try:
        yield
    finally:
        for handler in (normal, problems):
            package.removeHandler(handler)


@contextmanager
def _output_to(path: Path | None) -> Iterator[None]:
    """Send all output to the end of ``path``, if given. A windowless process has no console."""
    if path is None:
        yield
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with (
        path.open("a", encoding="utf-8") as file,
        redirect_stdout(file),
        redirect_stderr(file),
    ):
        yield


def _report(command: str, job: Callable[[], RunRecord]) -> int:
    """Run ``job``, log its row counts and warnings, and return the exit code."""
    try:
        run = job()
    except Exception as exc:
        details = "".join(f"\n  {note}" for note in getattr(exc, "__notes__", []))
        logger.error("%s failed: %s: %s%s", command, type(exc).__name__, exc, details)
        return 1
    for table, counts in run.row_counts.items():
        logger.info("%s: %s", table, ", ".join(f"{n} {what}" for what, n in counts.items()))
    for warning in run.warnings:
        logger.warning("%s", warning)
    if run.error:
        logger.error("%s", run.error)
    logger.info("%s: %s", command, run.status)
    return EXIT_CODES.get(run.status, 1)


if __name__ == "__main__":
    sys.exit(main())
