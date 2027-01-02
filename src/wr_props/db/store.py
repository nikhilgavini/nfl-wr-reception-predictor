"""DuckDB schema, shared database object, upserts and the run log.

All timestamps are naive UTC. ``features`` is derived data, so ``replace_features`` creates
it from the rows themselves.
"""

import json
import threading
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import duckdb
import polars as pl

DB_FILENAME = "wr_props.duckdb"

# spread_line follows nflverse: positive means the home team is favored.
SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_version (
    version INTEGER PRIMARY KEY,
    applied_at TIMESTAMP NOT NULL
);
CREATE TABLE IF NOT EXISTS games (
    season INTEGER NOT NULL,
    week INTEGER NOT NULL,
    game_id VARCHAR PRIMARY KEY,
    game_type VARCHAR NOT NULL,
    kickoff_utc TIMESTAMP NOT NULL,
    home_team VARCHAR NOT NULL,
    away_team VARCHAR NOT NULL,
    home_score INTEGER,
    away_score INTEGER,
    neutral_site BOOLEAN NOT NULL,
    home_rest INTEGER,
    away_rest INTEGER,
    spread_line DOUBLE,
    total_line DOUBLE,
    source VARCHAR NOT NULL,
    run_timestamp TIMESTAMP NOT NULL
);
CREATE TABLE IF NOT EXISTS players (
    player_id VARCHAR PRIMARY KEY,
    pfr_id VARCHAR,
    name VARCHAR NOT NULL,
    position VARCHAR NOT NULL,
    latest_team VARCHAR,
    status VARCHAR,
    rookie_season INTEGER,
    last_season INTEGER,
    source VARCHAR NOT NULL,
    run_timestamp TIMESTAMP NOT NULL
);
CREATE TABLE IF NOT EXISTS player_games (
    season INTEGER NOT NULL,
    week INTEGER NOT NULL,
    game_id VARCHAR NOT NULL,
    player_id VARCHAR NOT NULL,
    team VARCHAR NOT NULL,
    opponent VARCHAR NOT NULL,
    targets INTEGER NOT NULL,
    receptions INTEGER NOT NULL,
    receiving_yards INTEGER NOT NULL,
    receiving_air_yards INTEGER NOT NULL,
    receiving_tds INTEGER NOT NULL,
    target_share DOUBLE,
    air_yards_share DOUBLE,
    offense_snaps INTEGER,
    offense_pct DOUBLE,
    has_stat_row BOOLEAN NOT NULL,
    source VARCHAR NOT NULL,
    run_timestamp TIMESTAMP NOT NULL,
    PRIMARY KEY (season, week, game_id, player_id)
);
CREATE TABLE IF NOT EXISTS team_games (
    season INTEGER NOT NULL,
    week INTEGER NOT NULL,
    game_id VARCHAR NOT NULL,
    team VARCHAR NOT NULL,
    opponent VARCHAR NOT NULL,
    pass_attempts INTEGER NOT NULL,
    sacks INTEGER NOT NULL,
    carries INTEGER NOT NULL,
    targets INTEGER NOT NULL,
    air_yards INTEGER NOT NULL,
    source VARCHAR NOT NULL,
    run_timestamp TIMESTAMP NOT NULL,
    PRIMARY KEY (season, week, game_id, team)
);
CREATE TABLE IF NOT EXISTS weekly_rosters (
    season INTEGER NOT NULL,
    week INTEGER NOT NULL,
    team VARCHAR NOT NULL,
    player_id VARCHAR NOT NULL,
    status VARCHAR,
    source VARCHAR NOT NULL,
    run_timestamp TIMESTAMP NOT NULL,
    PRIMARY KEY (season, week, team, player_id)
);
CREATE TABLE IF NOT EXISTS injuries (
    season INTEGER NOT NULL,
    week INTEGER NOT NULL,
    team VARCHAR,
    player_id VARCHAR NOT NULL,
    report_status VARCHAR,
    practice_status VARCHAR,
    source VARCHAR NOT NULL,
    run_timestamp TIMESTAMP NOT NULL,
    PRIMARY KEY (season, week, player_id)
);
CREATE TABLE IF NOT EXISTS reception_lines (
    season INTEGER NOT NULL,
    week INTEGER NOT NULL,
    game_id VARCHAR NOT NULL,
    player_id VARCHAR NOT NULL,
    line DOUBLE NOT NULL,
    book_or_source VARCHAR NOT NULL,
    fetched_at TIMESTAMP NOT NULL,
    PRIMARY KEY (season, week, game_id, player_id, book_or_source)
);
-- line and everything derived from it is null while a WR is unpriced. p_over is the chance of
-- an over given that the line is not hit exactly; p_push is the chance that it is.
CREATE TABLE IF NOT EXISTS predictions (
    season INTEGER NOT NULL,
    week INTEGER NOT NULL,
    game_id VARCHAR NOT NULL,
    player_id VARCHAR NOT NULL,
    team VARCHAR NOT NULL,
    opponent VARCHAR NOT NULL,
    kickoff_utc TIMESTAMP NOT NULL,
    status VARCHAR NOT NULL CHECK (status IN ('priced', 'unpriced')),
    line DOUBLE,
    book_or_source VARCHAR,
    line_fetched_at TIMESTAMP,
    p_over DOUBLE,
    p_push DOUBLE,
    pick VARCHAR CHECK (pick IN ('OVER', 'UNDER')),
    baseline_p_over DOUBLE,
    roster_status VARCHAR,
    injury_status VARCHAR,
    practice_status VARCHAR,
    injuries_fetched_at TIMESTAMP,
    model VARCHAR NOT NULL,
    model_trained_at VARCHAR NOT NULL,
    run_timestamp TIMESTAMP NOT NULL,
    PRIMARY KEY (season, week, game_id, player_id)
);
CREATE TABLE IF NOT EXISTS graded_outcomes (
    season INTEGER NOT NULL,
    week INTEGER NOT NULL,
    game_id VARCHAR NOT NULL,
    player_id VARCHAR NOT NULL,
    line DOUBLE NOT NULL,
    p_over DOUBLE NOT NULL,
    pick VARCHAR NOT NULL,
    receptions INTEGER,
    result VARCHAR NOT NULL CHECK (result IN ('over', 'under', 'push', 'void')),
    hit BOOLEAN,
    run_timestamp TIMESTAMP NOT NULL,
    PRIMARY KEY (season, week, game_id, player_id)
);
CREATE TABLE IF NOT EXISTS runs (
    run_id VARCHAR PRIMARY KEY,
    kind VARCHAR NOT NULL,
    run_timestamp TIMESTAMP NOT NULL,
    finished_at TIMESTAMP NOT NULL,
    status VARCHAR NOT NULL,
    seasons INTEGER[] NOT NULL,
    sources JSON NOT NULL,
    row_counts JSON NOT NULL,
    warnings JSON NOT NULL,
    error VARCHAR
);
"""

# Each entry moves the schema up one version. Append new ones; never edit one that was released.
# The first also adopts a v1 database, which has these tables but no version.
MIGRATIONS = (SCHEMA,)

KEYS = {
    "games": ("game_id",),
    "players": ("player_id",),
    "player_games": ("season", "week", "game_id", "player_id"),
    "team_games": ("season", "week", "game_id", "team"),
    "reception_lines": ("season", "week", "game_id", "player_id", "book_or_source"),
    "predictions": ("season", "week", "game_id", "player_id"),
    "graded_outcomes": ("season", "week", "game_id", "player_id"),
}


@dataclass
class RunRecord:
    """One row of the ``runs`` table."""

    kind: str
    run_timestamp: datetime
    seasons: list[int]
    status: str = "failed"
    sources: dict[str, str] = field(default_factory=dict)
    row_counts: dict[str, dict[str, int]] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    error: str | None = None


def utc_now() -> datetime:
    """Return the current time as naive UTC, the format used in the database."""
    return datetime.now(UTC).replace(tzinfo=None)


class Database:
    """One database file, shared by every thread of this process.

    DuckDB allows one kind of connection per process, so all threads share one and each gets its
    own cursor. Reads run side by side; writes take turns. The file is open only while someone
    uses it, which lets other processes have it in between. A server that owns the file calls
    ``open`` once to keep it.

    Get instances from ``database``, so that one file never has two of them.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self._connection: duckdb.DuckDBPyConnection | None = None
        self._users = 0
        self._state = threading.Lock()  # guards the two fields above
        self._writing = threading.Lock()

    def open(self, *, attempts: int = 5, delay: float = 1.0) -> None:
        """Keep the file open until ``close``, creating it if needed."""
        self._acquire(create=True, attempts=attempts, delay=delay)

    def close(self) -> None:
        """Undo one ``open``."""
        self._release()

    @contextmanager
    def read(self) -> Iterator[duckdb.DuckDBPyConnection]:
        """Read from one consistent state of the data. Writing through this connection fails."""
        with self._cursor(create=False) as con:
            con.execute("BEGIN TRANSACTION READ ONLY")
            try:
                yield con
            finally:
                con.execute("ROLLBACK")

    @contextmanager
    def write(self) -> Iterator[duckdb.DuckDBPyConnection]:
        """Wait for other writers, then yield a connection. Never hold it during a download."""
        with self._writing, self._cursor(create=True) as con:
            yield con

    @contextmanager
    def _cursor(self, *, create: bool) -> Iterator[duckdb.DuckDBPyConnection]:
        connection = self._acquire(create=create)
        try:
            cursor = connection.cursor()
            try:
                yield cursor
            finally:
                cursor.close()
        finally:
            self._release()

    def _acquire(
        self, *, create: bool, attempts: int = 5, delay: float = 1.0
    ) -> duckdb.DuckDBPyConnection:
        with self._state:
            if self._connection is None:
                self._connection = self._connect(create, attempts, delay)
            self._users += 1
            return self._connection

    def _release(self) -> None:
        with self._state:
            self._users -= 1
            if self._users == 0 and self._connection is not None:
                self._connection.close()
                self._connection = None

    def _connect(self, create: bool, attempts: int, delay: float) -> duckdb.DuckDBPyConnection:
        """Open the file, waiting briefly if another process holds it, and migrate it."""
        if create:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        elif not self.path.exists():
            raise FileNotFoundError(f"no database at {self.path}; run `wr-props ingest` first")
        for attempt in range(1, attempts + 1):
            try:
                connection = duckdb.connect(str(self.path))
                break
            except duckdb.IOException:
                if attempt == attempts:
                    raise
                time.sleep(delay)
        try:
            migrate(connection)
        except BaseException:
            connection.close()
            raise
        return connection


_databases: dict[Path, Database] = {}
_databases_lock = threading.Lock()


def database(path: Path) -> Database:
    """Return this process's one ``Database`` for the file at ``path``."""
    key = path.resolve()
    with _databases_lock:
        if key not in _databases:
            _databases[key] = Database(key)
        return _databases[key]


def migrate(con: duckdb.DuckDBPyConnection) -> None:
    """Bring the schema up to date. A current database is only checked, not written to."""
    current = 0
    if has_table(con, "schema_version"):
        current = con.execute("SELECT max(version) FROM schema_version").fetchall()[0][0]
    if current > len(MIGRATIONS):
        raise ValueError(
            f"the database has schema version {current}, but this wr-props only knows "
            f"{len(MIGRATIONS)}; use a newer version of the code"
        )
    for version, sql in enumerate(MIGRATIONS[current:], current + 1):
        with transaction(con):
            con.execute(sql)
            con.execute("INSERT INTO schema_version VALUES (?, ?)", [version, utc_now()])


@contextmanager
def transaction(con: duckdb.DuckDBPyConnection) -> Iterator[None]:
    """Commit on success and roll everything back on any error."""
    con.execute("BEGIN")
    try:
        yield
    except BaseException:
        con.execute("ROLLBACK")
        raise
    con.execute("COMMIT")


def has_table(con: duckdb.DuckDBPyConnection, table: str) -> bool:
    """Return whether ``table`` exists. ``features`` does not until it is first built."""
    return bool(
        con.execute("SELECT 1 FROM duckdb_tables() WHERE table_name = ?", [table]).fetchall()
    )


def count_rows(con: duckdb.DuckDBPyConnection, table: str) -> int:
    """Return the number of rows in ``table``."""
    # fetchall, not fetchone: DuckDB blocks the connection until a result is used up.
    return int(con.execute(f"SELECT count(*) FROM {table}").fetchall()[0][0])


def upsert(con: duckdb.DuckDBPyConnection, table: str, rows: pl.DataFrame) -> dict[str, int]:
    """Insert or update ``rows`` by the table's key. Returns received and added counts."""
    keys = KEYS[table]
    columns = ", ".join(rows.columns)
    updates = ", ".join(f"{c} = excluded.{c}" for c in rows.columns if c not in keys)
    before = count_rows(con, table)
    con.register("incoming", rows)
    try:
        con.execute(
            f"INSERT INTO {table} ({columns}) SELECT {columns} FROM incoming "
            f"ON CONFLICT ({', '.join(keys)}) DO UPDATE SET {updates}"
        )
    finally:
        con.unregister("incoming")
    return {"received": rows.height, "added": count_rows(con, table) - before}


def remove_stale_player_games(
    con: duckdb.DuckDBPyConnection, rows: pl.DataFrame, game_ids: Sequence[str]
) -> int:
    """Delete rows of ``game_ids`` that a source correction removed. Returns the count.

    Pass only games that every source covers, so missing data never deletes good rows.
    """
    before = count_rows(con, "player_games")
    con.register("incoming", rows.select("game_id", "player_id"))
    con.register("covered", pl.DataFrame({"game_id": list(game_ids)}, schema={"game_id": pl.Utf8}))
    try:
        con.execute(
            "DELETE FROM player_games WHERE game_id IN (SELECT game_id FROM covered) "
            "AND NOT EXISTS (SELECT 1 FROM incoming i WHERE i.game_id = player_games.game_id "
            "AND i.player_id = player_games.player_id)"
        )
    finally:
        con.unregister("incoming")
        con.unregister("covered")
    return before - count_rows(con, "player_games")


def replace_season(
    con: duckdb.DuckDBPyConnection, table: str, season: int, rows: pl.DataFrame
) -> dict[str, int]:
    """Replace one season of ``table``, so a status that was withdrawn does not linger."""
    columns = ", ".join(rows.columns)
    con.execute(f"DELETE FROM {table} WHERE season = ?", [season])
    con.register("incoming", rows)
    try:
        con.execute(f"INSERT INTO {table} ({columns}) SELECT {columns} FROM incoming")
    finally:
        con.unregister("incoming")
    return {"rows": rows.height}


def remove_withdrawn_predictions(
    con: duckdb.DuckDBPyConnection, rows: pl.DataFrame, now: datetime
) -> int:
    """Delete predictions not in ``rows`` whose game has not kicked off. Returns the count.

    This drops WRs who left the active roster. Predictions of started games are never touched.
    """
    before = count_rows(con, "predictions")
    con.register("incoming", rows.select("game_id", "player_id"))
    try:
        con.execute(
            "DELETE FROM predictions WHERE game_id IN "
            "(SELECT game_id FROM games WHERE kickoff_utc > ? AND home_score IS NULL) "
            "AND NOT EXISTS (SELECT 1 FROM incoming i WHERE i.game_id = predictions.game_id "
            "AND i.player_id = predictions.player_id)",
            [now],
        )
    finally:
        con.unregister("incoming")
    return before - count_rows(con, "predictions")


def replace_features(con: duckdb.DuckDBPyConnection, rows: pl.DataFrame) -> dict[str, int]:
    """Replace the whole ``features`` table, so removed or corrected games leave nothing behind."""
    con.register("incoming", rows)
    try:
        con.execute("CREATE OR REPLACE TABLE features AS SELECT * FROM incoming")
    finally:
        con.unregister("incoming")
    con.execute("ALTER TABLE features ADD PRIMARY KEY (season, week, game_id, player_id)")
    return {"rows": count_rows(con, "features")}


@contextmanager
def log_failure(path: Path, run: RunRecord) -> Iterator[None]:
    """Record ``run`` as failed if the block raises, then let the error through."""
    try:
        yield
    except Exception as exc:
        run.status = "failed"
        run.error = f"{type(exc).__name__}: {exc}"
        try:
            with database(path).write() as con:
                record_run(con, run, utc_now())
        except Exception as log_exc:
            exc.add_note(f"The failure could not be logged either: {log_exc}")
        raise


def record_run(con: duckdb.DuckDBPyConnection, run: RunRecord, finished_at: datetime) -> None:
    """Append ``run`` to the run log."""
    con.execute(
        "INSERT INTO runs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            str(uuid4()),
            run.kind,
            run.run_timestamp,
            finished_at,
            run.status,
            run.seasons,
            json.dumps(run.sources),
            json.dumps(run.row_counts),
            json.dumps(run.warnings),
            run.error,
        ],
    )
