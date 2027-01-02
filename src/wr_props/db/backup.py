"""Copies of the database. Lines, predictions and grades cannot be downloaded again."""

import re
from collections.abc import Iterable
from datetime import UTC, date, datetime
from pathlib import Path

import duckdb

from wr_props.db import store
from wr_props.scheduler.season import EASTERN

BACKUP_DIR = "backups"  # inside the data folder
DAILY, WEEKLY = 14, 8
# Only files named like this are ever deleted. Copies made by hand or before a release stay.
DAILY_NAME = re.compile(r"wr_props-(\d{4}-\d{2}-\d{2})\.duckdb")


def back_up_daily(data_dir: Path, now: datetime) -> Path | None:
    """Make today's backup and delete expired ones. Returns None if today already has one.

    Days are Eastern. This goes through the app's own connection, because no other process can
    open the database while the app runs.
    """
    today = now.replace(tzinfo=UTC).astimezone(EASTERN).date()
    folder = data_dir / BACKUP_DIR
    target = folder / f"wr_props-{today}.duckdb"
    if target.exists():
        return None
    with store.database(data_dir / store.DB_FILENAME).write() as con:
        source = con.execute("SELECT current_database()").fetchall()[0][0]
        _copy(con, source, target)
    files = {date.fromisoformat(m[1]): f for f in folder.iterdir() if (m := _daily(f))}
    for day in files.keys() - kept(files):
        files[day].unlink()
    return target


def copy_closed(path: Path, target: Path) -> None:
    """Copy a database that no process has open. Unlike opening it, this never migrates it."""
    if not path.exists():
        raise FileNotFoundError(f"no database at {path}")
    if target.exists():
        raise FileExistsError(f"{target} already exists")
    with duckdb.connect() as con:
        con.execute(f"ATTACH {_quoted(path)} AS live (READ_ONLY)")
        _copy(con, "live", target)


def kept(days: Iterable[date]) -> set[date]:
    """Return the days to keep: the newest 14, and the last one of each of the newest 8 weeks."""
    newest = sorted(days, reverse=True)
    weeks: dict[tuple[int, int], date] = {}
    for day in newest:
        weeks.setdefault(day.isocalendar()[:2], day)
    return {*newest[:DAILY], *list(weeks.values())[:WEEKLY]}


def _daily(file: Path) -> re.Match[str] | None:
    return DAILY_NAME.fullmatch(file.name)


def _copy(con: duckdb.DuckDBPyConnection, source: str, target: Path) -> None:
    """Write ``source`` to ``target``, which appears only once it is complete."""
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + ".partial")
    partial.unlink(missing_ok=True)
    con.execute(f"ATTACH {_quoted(partial)} AS backup")
    try:
        con.execute(f'COPY FROM DATABASE "{source}" TO backup')
        if _row_counts(con, source) != _row_counts(con, "backup"):
            raise OSError("the backup does not have the same rows as the database")
    finally:
        con.execute("DETACH backup")
    partial.replace(target)


def _row_counts(con: duckdb.DuckDBPyConnection, name: str) -> dict[str, int]:
    tables = con.execute(
        "SELECT table_name FROM duckdb_tables() WHERE database_name = ?", [name]
    ).fetchall()
    return {
        table: con.execute(f'SELECT count(*) FROM "{name}"."{table}"').fetchall()[0][0]
        for (table,) in tables
    }


def _quoted(path: Path) -> str:
    return "'" + str(path).replace("'", "''") + "'"
