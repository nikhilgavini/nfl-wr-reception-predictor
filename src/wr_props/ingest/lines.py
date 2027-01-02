"""Save reception lines, from a CSV file or typed by hand, into ``reception_lines``.

A bad row never blocks the good ones: it is skipped and named in the run's warnings.
"""

import csv
import re
import unicodedata
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

import duckdb
import polars as pl

from wr_props.db import store
from wr_props.ingest.nflverse import CURRENT_TEAM_CODES

REQUIRED = ("season", "week", "player", "line")
OPTIONAL = ("team", "player_id", "book_or_source")
DEFAULT_SOURCE = "csv"
# Reserved for lines typed into the dashboard, which take priority over every other source.
MANUAL_SOURCE = "manual"
MIN_LINE, MAX_LINE = 0.5, 10.5  # also the range the models are trained on

# Spellings that sportsbooks use for nflverse teams.
TEAM_ALIASES = CURRENT_TEAM_CODES | {"JAC": "JAX", "WSH": "WAS", "LAR": "LA"}
SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "v"}

LINE_SCHEMA: dict[str, pl.DataType | type[pl.DataType]] = {
    "season": pl.Int32,
    "week": pl.Int32,
    "game_id": pl.String,
    "player_id": pl.String,
    "line": pl.Float64,
    "book_or_source": pl.String,
    "fetched_at": pl.Datetime("us"),
}


def name_key(name: str) -> str:
    """Reduce a name to letters and digits, so ``A.J. Brown Jr.`` matches ``AJ Brown``."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    words = re.sub(r"[^a-z0-9\s-]", "", plain).replace("-", " ").split()
    while len(words) > 1 and words[-1] in SUFFIXES:
        words.pop()
    return "".join(words)


def parse_line(text: str) -> float:
    """Return a whole or half-point line within the supported range, or raise ``ValueError``."""
    try:
        line = float(text)
    except ValueError:
        raise ValueError(f"line {text!r} is not a number") from None
    if not (MIN_LINE <= line <= MAX_LINE and (2 * line).is_integer()):
        raise ValueError(f"line {text} is not a whole or half number from {MIN_LINE} to {MAX_LINE}")
    return line


def read_csv(path: Path) -> list[tuple[int, dict[str, str]]]:
    """Return each data row with its line number in the file. Extra columns are ignored."""
    with path.open(encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file)
        header = [(name or "").strip().lower() for name in reader.fieldnames or []]
        missing = [c for c in REQUIRED if c not in header]
        if missing:
            raise ValueError(f"{path.name} lacks columns: {', '.join(missing)}")
        reader.fieldnames = header
        return [
            (reader.line_num, {c: (row.get(c) or "").strip() for c in (*REQUIRED, *OPTIONAL)})
            for row in reader
        ]


def _open_games(con: duckdb.DuckDBPyConnection, now: datetime) -> list[dict[str, Any]]:
    """Return the WRs with features for a game that has not kicked off."""
    rows: list[dict[str, Any]] = (
        con.sql(
            "SELECT f.season, f.week, f.game_id, f.player_id, f.team, p.name "
            "FROM features f JOIN games g USING (game_id) JOIN players p USING (player_id) "
            "WHERE g.kickoff_utc > ? AND g.home_score IS NULL",
            params=[now],
        )
        .pl()
        .to_dicts()
    )
    return rows


def _match(row: dict[str, str], by_name: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    """Return the one open WR game that ``row`` describes, or raise ``ValueError``."""
    if row["player_id"]:
        found = [
            g for games in by_name.values() for g in games if g["player_id"] == row["player_id"]
        ]
    else:
        found = by_name.get(name_key(row["player"]), [])
    if row["team"]:
        team = row["team"].upper()
        found = [g for g in found if g["team"] == TEAM_ALIASES.get(team, team)]
    found = [g for g in found if (str(g["season"]), str(g["week"])) == (row["season"], row["week"])]
    if not found:
        raise ValueError("no active WR with that name, team and week has a game still to start")
    if len(found) > 1:
        raise ValueError("matches several WRs; add a team or player_id column")
    return found[0]


def import_lines(data_dir: Path, path: Path, now: datetime | None = None) -> store.RunRecord:
    """Save the lines in ``path`` and log the run, which is ``partial`` if rows were skipped.

    Only games that have not kicked off are accepted, so a line can never be entered after
    the fact. Importing the same source again replaces its earlier line.
    """
    db_path = data_dir / store.DB_FILENAME
    if not db_path.exists():
        raise FileNotFoundError(f"no database at {db_path}; run `wr-props ingest` first")
    run = store.RunRecord("lines", now or store.utc_now(), [], sources={"lines": path.name})
    with store.log_failure(db_path, run):
        rows = read_csv(path)
        with store.database(db_path).write() as con:
            if not store.has_table(con, "features"):
                raise ValueError("no features; run `wr-props features` first")
            by_name = defaultdict(list)
            for game in _open_games(con, run.run_timestamp):
                by_name[name_key(game["name"])].append(game)
            accepted: dict[tuple[str, str, str], dict[str, Any]] = {}
            for number, row in rows:
                try:
                    source = row["book_or_source"] or DEFAULT_SOURCE
                    if source.lower() == MANUAL_SOURCE:
                        raise ValueError(f"source {source!r} is reserved for the dashboard")
                    line = parse_line(row["line"])
                    game = _match(row, by_name)
                    key = (game["game_id"], game["player_id"], source)
                    if key in accepted:
                        raise ValueError("repeats an earlier row for the same WR and source")
                except ValueError as exc:
                    run.warnings.append(f"row {number} ({row['player']}) skipped: {exc}")
                    continue
                accepted[key] = {c: game[c] for c in ("season", "week", "game_id", "player_id")} | {
                    "line": line,
                    "book_or_source": source,
                    "fetched_at": run.run_timestamp,
                }
            lines = pl.DataFrame(list(accepted.values()), schema=LINE_SCHEMA)
            run.seasons = sorted(set(lines["season"]))
            with store.transaction(con):
                counts = store.upsert(con, "reception_lines", lines)
                run.row_counts["reception_lines"] = counts | {"skipped": len(rows) - lines.height}
                run.status = "partial" if run.warnings else "success"
                store.record_run(con, run, store.utc_now())
    return run


def save_manual_line(
    data_dir: Path, game_id: str, player_id: str, line: float | None, now: datetime | None = None
) -> store.RunRecord:
    """Save a line typed by the user, or remove the saved one if ``line`` is None. Logs the run.

    Like imported lines, it is refused once the game has kicked off.
    """
    db_path = data_dir / store.DB_FILENAME
    run = store.RunRecord("lines", now or store.utc_now(), [], sources={"lines": MANUAL_SOURCE})
    with store.log_failure(db_path, run):
        if line is not None:
            line = parse_line(str(line))
        with store.database(db_path).write() as con:
            # Waiting for the lock takes time, so check the clock again here.
            run.run_timestamp = now or store.utc_now()
            found = [
                g
                for g in _open_games(con, run.run_timestamp)
                if (g["game_id"], g["player_id"]) == (game_id, player_id)
            ]
            if not found:
                raise ValueError("this WR has no game still to start, so the line cannot change")
            key = {c: found[0][c] for c in ("season", "week", "game_id", "player_id")}
            run.seasons = [key["season"]]
            with store.transaction(con):
                if line is None:
                    removed = con.execute(
                        "DELETE FROM reception_lines WHERE game_id = ? AND player_id = ? "
                        "AND book_or_source = ? RETURNING 1",
                        [game_id, player_id, MANUAL_SOURCE],
                    ).fetchall()
                    run.row_counts["reception_lines"] = {"removed": len(removed)}
                else:
                    values = {
                        "line": line,
                        "book_or_source": MANUAL_SOURCE,
                        "fetched_at": run.run_timestamp,
                    }
                    row = pl.DataFrame([key | values], schema=LINE_SCHEMA)
                    run.row_counts["reception_lines"] = store.upsert(con, "reception_lines", row)
                run.status = "success"
                store.record_run(con, run, store.utc_now())
    return run
