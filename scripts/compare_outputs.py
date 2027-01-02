"""Prove that two versions of the code give the same features, picks, probabilities and grades.

``check`` runs the v1.0.0 code and the code in this folder on copies of the same database and
compares the results. ``capture`` and ``compare`` do the two halves separately, for versions or
machines that cannot run side by side:

    uv run python scripts/compare_outputs.py check --data-dir data/v2-test/data \\
        --model-dir data/v2-test/models

Nothing is written to the given folders. nflverse has no sportsbook lines, so the comparison
makes some up. They exist only in a temporary copy of the database, which is deleted.
"""

import argparse
import io
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

import duckdb
import polars as pl

from wr_props.features.pipeline import run_features
from wr_props.models.artifact import load_model
from wr_props.models.grid import add_recent_receptions
from wr_props.models.scoring import UPCOMING, predict_rows, run_score

# Only use what v1.0.0 also has: ``check`` runs this file against that version's package.

DB_FILENAME = "wr_props.duckdb"
REFERENCE = "v1.0.0"
TOLERANCE = 1e-9
LINE_SOURCE = "comparison"
KEYS = ["season", "week", "game_id", "player_id"]
LINES = [0.5 * n for n in range(1, 22)]  # 0.5 to 10.5, with the whole numbers that can push
TABLES = ("features", "predictions", "grades", "line_range")


def capture(data_dir: Path, model_dir: Path, out: Path) -> None:
    """Save what this code computes from a copy of the database, one Parquet file per table."""
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        copy = Path(folder)
        db = copy / DB_FILENAME
        shutil.copyfile(data_dir / DB_FILENAME, db)
        run_features(copy)
        week = _reopen_last_finished_week(db)
        run_score(copy, model_dir, now=week[2])
        with duckdb.connect(str(db)) as con:
            # Price the upcoming games the comparison has no saved line for, at every line.
            model = load_model(model_dir)
            upcoming = con.sql(UPCOMING, params=[week[2], week[2]]).pl()
            history, games = (con.sql(f"SELECT * FROM {t}").pl() for t in ("player_games", "games"))
            rows = add_recent_receptions(upcoming, history, games)
            grid = rows.with_columns(line=pl.lit(LINES)).explode("line")
            # predict_rows joins on the WR, so give it one line at a time.
            priced = [
                predict_rows(model, part) for part in grid.partition_by("line", maintain_order=True)
            ]
            _save(pl.concat(priced).select(*KEYS, "line", *_PRICES), out, "line_range")
            con.execute(
                "UPDATE games SET home_score = s.home_score FROM scores s "
                "WHERE games.game_id = s.game_id"
            )
        run_score(copy, model_dir, now=week[3])
        with duckdb.connect(str(db), read_only=True) as con:
            _save(con.sql("SELECT * FROM features").pl(), out, "features")
            _save(con.sql("SELECT * FROM predictions").pl(), out, "predictions")
            _save(con.sql("SELECT * FROM graded_outcomes").pl(), out, "grades")


_PRICES = ("status", "pick", "p_over", "p_push", "baseline_p_over")


def _reopen_last_finished_week(db: Path) -> tuple[int, int, datetime, datetime]:
    """Make the last finished week look unplayed and give its WRs made-up lines.

    Returns the season, the week, a moment before its first kickoff and one after its last.
    The scores are kept in ``scores``, so the week can be finished and graded afterwards.
    """
    with duckdb.connect(str(db)) as con:
        season, week, first, last = con.sql(
            "SELECT season, week, min(kickoff_utc), max(kickoff_utc) FROM games GROUP BY ALL "
            "HAVING count(home_score) = count(*) ORDER BY season DESC, week DESC LIMIT 1"
        ).fetchall()[0]
        before = first - timedelta(hours=3)
        con.execute(
            "CREATE TABLE scores AS SELECT game_id, home_score FROM games "
            "WHERE season = ? AND week = ?",
            [season, week],
        )
        con.execute(
            "UPDATE games SET home_score = NULL WHERE game_id IN (SELECT game_id FROM scores)"
        )
        # Real lines and results stay out of it, so every WR is treated the same way.
        for table in ("reception_lines", "predictions", "graded_outcomes"):
            con.execute(f"DELETE FROM {table}")
        # Lines follow the WR's average. Every third one is a whole number; every 20th WR has none.
        con.execute(
            "INSERT INTO reception_lines "
            "SELECT season, week, game_id, player_id, "
            "least(greatest(floor(coalesce(receptions_l10, 0.7)) + if(n % 3 = 0, 1, 0.5), 0.5), "
            "10.5), ?, ? FROM (SELECT *, row_number() OVER (ORDER BY game_id, player_id) AS n "
            "FROM features WHERE (season, week) = (?, ?)) WHERE n % 20 > 0",
            [LINE_SOURCE, before - timedelta(hours=1), season, week],
        )
    return season, week, before, last + timedelta(days=1)


def _save(rows: pl.DataFrame, out: Path, name: str) -> None:
    keys = [*KEYS, "line"] if name == "line_range" else KEYS
    rows.sort(keys).write_parquet(out / f"{name}.parquet")


def compare(reference: Path, candidate: Path) -> list[str]:
    """Print how the captures differ. Returns the problems, which is empty if they agree."""
    problems: list[str] = []
    for table in TABLES:
        a, b = (pl.read_parquet(d / f"{table}.parquet") for d in (reference, candidate))
        # Run times differ between captures by design.
        a, b = (rows.drop("run_timestamp", strict=False) for rows in (a, b))
        if a.schema != b.schema or a.height != b.height:
            problems.append(f"{table}: {a.height} rows vs. {b.height}, or other columns")
            continue
        if a.is_empty():
            problems.append(f"{table}: nothing to compare")
            continue
        largest = 0.0
        for column in a.columns:
            x, y = a[column], b[column]
            if x.equals(y, null_equal=True):
                continue
            estimated = table != "features" and column in ("p_over", "p_push", "baseline_p_over")
            if not estimated or not x.is_null().equals(y.is_null()):
                count = x.ne_missing(y).sum()
                problems.append(f"{table}.{column}: {count} values differ")
                continue
            gap = (x - y).abs().max()
            # A gap that is not a number must fail as well.
            if not isinstance(gap, float) or not gap <= TOLERANCE:
                problems.append(f"{table}.{column}: differs by up to {gap}")
            else:
                largest = max(largest, gap)
        print(f"{table}: {a.height} rows, {a.width} columns, largest accepted gap {largest:.1e}")
    for problem in problems:
        print(f"DIFFERENT  {problem}")
    print("The outputs differ." if problems else "The outputs match.")
    return problems


def check(data_dir: Path, model_dir: Path, reference: str) -> list[str]:
    """Capture with the code of git ``reference`` and with this folder's, then compare."""
    root = Path(__file__).resolve().parents[1]
    archive = subprocess.run(
        ["git", "archive", "--format=tar", reference, "src"],
        cwd=root,
        check=True,
        capture_output=True,
    ).stdout
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        old = Path(folder) / "code"
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            tar.extractall(old, filter="data")
        jobs = []
        for name, source in (("reference", old / "src"), ("candidate", root / "src")):
            command = [sys.executable, str(Path(__file__).resolve()), "capture"]
            command += ["--data-dir", str(data_dir), "--model-dir", str(model_dir)]
            command += ["--out", str(Path(folder) / name)]
            env = os.environ | {"PYTHONPATH": str(source)}
            jobs.append((name, subprocess.Popen(command, env=env)))
        # Wait for both before judging either, so none is left running.
        codes = {name: job.wait() for name, job in jobs}
        if failed := [name for name, code in codes.items() if code]:
            return [f"capture failed: {', '.join(failed)}"]
        return compare(Path(folder) / "reference", Path(folder) / "candidate")


def main() -> int:
    """Run the command and return 1 if the outputs differ."""
    parser = argparse.ArgumentParser(description="Compare the outputs of two code versions.")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("check", "capture"):
        command = commands.add_parser(name)
        command.add_argument("--data-dir", type=Path, required=True)
        command.add_argument("--model-dir", type=Path, required=True)
        if name == "check":
            command.add_argument("--reference", default=REFERENCE, help="git tag or commit")
        else:
            command.add_argument("--out", type=Path, required=True)
    both = commands.add_parser("compare")
    both.add_argument("reference", type=Path)
    both.add_argument("candidate", type=Path)
    args = parser.parse_args()
    if args.command == "capture":
        import wr_props

        print(f"capturing with {Path(wr_props.__file__).parent}", flush=True)
        capture(args.data_dir, args.model_dir, args.out)
        return 0
    if args.command == "compare":
        problems = compare(args.reference, args.candidate)
    else:
        problems = check(args.data_dir, args.model_dir, args.reference)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
