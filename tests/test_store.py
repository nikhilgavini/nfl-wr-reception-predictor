"""Tests for the shared database object and schema migrations."""

import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import duckdb
import pytest

from wr_props.db import store


@pytest.fixture
def db(tmp_path: Path) -> store.Database:
    return store.database(tmp_path / store.DB_FILENAME)


def add_team_week(con: duckdb.DuckDBPyConnection, week: int) -> None:
    con.execute(
        "INSERT INTO weekly_rosters VALUES (2024, ?, 'AAA', 'p', 'ACT', 'test', now()::TIMESTAMP)",
        [week],
    )


def test_one_file_has_one_database(tmp_path: Path) -> None:
    (tmp_path / "folder").mkdir()
    same = tmp_path / "folder" / ".." / store.DB_FILENAME
    assert store.database(tmp_path / store.DB_FILENAME) is store.database(same)


def test_reading_never_creates_or_changes_a_database(db: store.Database) -> None:
    with pytest.raises(FileNotFoundError, match="wr-props ingest"), db.read():
        pass
    assert not db.path.exists()
    with db.write():
        pass
    with db.read() as con, pytest.raises(duckdb.Error, match="read-only"):
        add_team_week(con, 1)


def test_reads_go_on_during_a_write_and_keep_their_state(db: store.Database) -> None:
    with db.write() as con:
        add_team_week(con, 1)
    with db.read() as early:
        assert store.count_rows(early, "weekly_rosters") == 1
        with db.write() as con:
            with store.transaction(con):
                add_team_week(con, 2)
                with db.read() as during:
                    assert store.count_rows(during, "weekly_rosters") == 1
            assert store.count_rows(early, "weekly_rosters") == 1
    with db.read() as con:
        assert store.count_rows(con, "weekly_rosters") == 2


def test_writes_take_turns(db: store.Database) -> None:
    inside = threading.Semaphore(1)

    def write(week: int) -> None:
        with db.write() as con:
            assert inside.acquire(blocking=False)
            add_team_week(con, week)
            inside.release()

    with ThreadPoolExecutor(8) as pool:
        list(pool.map(write, range(24)))
    with db.read() as con:
        assert store.count_rows(con, "weekly_rosters") == 24


def test_a_failed_write_is_undone_and_frees_the_database(db: store.Database) -> None:
    with pytest.raises(ValueError), db.write() as con, store.transaction(con):
        add_team_week(con, 1)
        raise ValueError
    with db.write() as con:
        assert store.count_rows(con, "weekly_rosters") == 0
    # The file is closed between uses, so another process can have it.
    duckdb.connect(str(db.path), config={"access_mode": "read_only"}).close()


def test_an_opened_database_stays_open(db: store.Database) -> None:
    db.open()
    with db.read():
        pass
    with pytest.raises(duckdb.Error):  # DuckDB refuses a second kind of connection
        duckdb.connect(str(db.path), read_only=True)
    db.close()
    duckdb.connect(str(db.path), read_only=True).close()


def test_a_v1_database_is_adopted_with_its_data(db: store.Database) -> None:
    with db.write() as con:
        add_team_week(con, 1)
        con.execute("DROP TABLE schema_version")  # v1 had the same tables but no version
    with db.read() as con:
        assert con.execute("SELECT version FROM schema_version").fetchall() == [(1,)]
        assert store.count_rows(con, "weekly_rosters") == 1


def test_migrations_run_once_and_a_failed_one_leaves_nothing(
    db: store.Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    with db.write():
        pass
    broken = "CREATE TABLE extra (a INTEGER); SELECT * FROM missing"
    monkeypatch.setattr(store, "MIGRATIONS", (store.SCHEMA, broken))
    with pytest.raises(duckdb.CatalogException), db.write():
        pass
    monkeypatch.setattr(store, "MIGRATIONS", (store.SCHEMA, "CREATE TABLE extra (a INTEGER)"))
    for _ in range(2):
        with db.write() as con:
            assert store.count_rows(con, "extra") == 0
            assert store.count_rows(con, "schema_version") == 2


def test_a_newer_database_is_refused(db: store.Database) -> None:
    with db.write() as con:
        con.execute("INSERT INTO schema_version VALUES (99, now()::TIMESTAMP)")
    with pytest.raises(ValueError, match="newer version"), db.read():
        pass
