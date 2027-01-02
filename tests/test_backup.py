"""Tests for the daily backup, which ones are kept, and the copy made before a release."""

from datetime import date, datetime, timedelta
from pathlib import Path

import duckdb
import pytest

from test_ingest import FakeNflverse, query
from test_scheduler import BEFORE, add_manual, refresh
from wr_props.cli import main
from wr_props.db import store
from wr_props.db.backup import back_up_daily, kept

TODAY = f"wr_props-{BEFORE:%Y-%m-%d}.duckdb"


def names(data: Path) -> set[str]:
    return {file.name for file in (data / "backups").iterdir()}


def test_first_update_of_a_day_makes_a_backup_that_works(data: Path, source: FakeNflverse) -> None:
    add_manual(data, 4.5, BEFORE)
    db = store.database(data / store.DB_FILENAME)
    db.open()  # as in the app, which never lets go of the file
    try:
        assert refresh(data, source, BEFORE).warnings == []
        assert names(data) == {TODAY}
        assert back_up_daily(data, BEFORE + timedelta(hours=1)) is None
    finally:
        db.close()

    restored = data / "restored"
    restored.mkdir()
    (data / "backups" / TODAY).rename(restored / store.DB_FILENAME)
    for table in ("reception_lines", "predictions", "features", "player_games", "schema_version"):
        rows = f"SELECT * FROM {table} ORDER BY ALL"
        assert query(restored, rows) == query(data, rows) != []
    # Saving again needs the primary keys, so this shows that they were copied too.
    assert refresh(restored, source, BEFORE + timedelta(hours=2)).status == "success"


def test_days_are_eastern(data: Path) -> None:
    saved = back_up_daily(data, datetime(2025, 1, 6, 1))
    assert saved and saved.name == "wr_props-2025-01-05.duckdb"


def test_a_failed_backup_is_a_warning(data: Path, source: FakeNflverse) -> None:
    (data / "backups").write_text("in the way", encoding="utf-8")
    run = refresh(data, source, BEFORE)
    assert run.status == "success"
    assert len(run.warnings) == 1 and "no backup was made today" in run.warnings[0]
    stored = query(data, "SELECT warnings FROM runs WHERE kind = 'run'")
    assert "no backup was made today" in str(stored)


def test_keeps_14_days_and_8_weeks() -> None:
    first = date(2026, 9, 1)
    days: set[date] = set()
    for n in range(120):  # as in the app: one more each day, then delete
        days = kept(days | {first + timedelta(n)})
    last = first + timedelta(119)  # Tuesday 2026-12-29
    daily = {last - timedelta(n) for n in range(14)}
    sundays = {date(2026, 12, 27) - timedelta(weeks=n) for n in range(7)}
    assert days == daily | sundays


def test_only_daily_backups_are_deleted(data: Path) -> None:
    folder = data / "backups"
    folder.mkdir()
    old = [f"wr_props-2024-{month:02}-01.duckdb" for month in range(1, 13)]
    others = ["wr_props-2024-01-01-before-v2.duckdb", "notes.txt"]
    days = [f"wr_props-2025-01-{day:02}.duckdb" for day in range(1, 5)]
    for name in (*old, *others, *days):
        (folder / name).touch()
    back_up_daily(data, BEFORE)
    assert names(data) == {TODAY, *others, *days, *old[-9:]}


def test_backup_command_copies_without_migrating(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    target = tmp_path / "backups" / "it's before.duckdb"
    command = ["backup", str(target), "--data-dir", str(tmp_path)]
    assert main(command) == 1
    assert "no database" in capsys.readouterr().err
    with duckdb.connect(str(tmp_path / store.DB_FILENAME)) as con:
        con.execute("CREATE TABLE old (n INTEGER); INSERT INTO old VALUES (7)")
    assert main(command) == 0
    with duckdb.connect(str(target), read_only=True) as con:
        assert con.sql("SHOW TABLES").fetchall() == [("old",)]
        assert con.sql("SELECT n FROM old").fetchall() == [(7,)]
    assert main(command) == 1
    assert "already exists" in capsys.readouterr().err
