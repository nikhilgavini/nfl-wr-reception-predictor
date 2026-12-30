"""The only module that talks to ``nflreadpy``: downloads and schema checks."""

from collections.abc import Callable

import nflreadpy
import polars as pl
import truststore
from nflreadpy.config import update_config

SCHEDULES = "schedules"
PLAYERS = "players"
PLAYER_STATS = "player_stats"
SNAP_COUNTS = "snap_counts"
WEEKLY_ROSTERS = "weekly_rosters"
INJURIES = "injuries"

# Earliest season checked against real data for every source.
FIRST_SEASON = 2016

# Fetches one dataset; season is None for datasets that come as a single file.
Fetch = Callable[[str, int | None], pl.DataFrame]

REQUIRED_COLUMNS: dict[str, dict[str, type[pl.DataType]]] = {
    SCHEDULES: {
        "game_id": pl.String,
        "season": pl.Int32,
        "week": pl.Int32,
        "game_type": pl.String,
        "gameday": pl.String,
        "gametime": pl.String,
        "home_team": pl.String,
        "away_team": pl.String,
        "home_score": pl.Int32,
        "away_score": pl.Int32,
        "location": pl.String,
        "home_rest": pl.Int32,
        "away_rest": pl.Int32,
        "spread_line": pl.Float64,
        "total_line": pl.Float64,
    },
    PLAYERS: {
        "gsis_id": pl.String,
        "pfr_id": pl.String,
        "display_name": pl.String,
        "position": pl.String,
        "latest_team": pl.String,
        "status": pl.String,
        "rookie_season": pl.Int32,
        "last_season": pl.Int32,
    },
    PLAYER_STATS: {
        "season": pl.Int32,
        "week": pl.Int32,
        "game_id": pl.String,
        "player_id": pl.String,
        "team": pl.String,
        "opponent_team": pl.String,
        "attempts": pl.Int32,
        "sacks_suffered": pl.Int32,
        "passing_air_yards": pl.Int32,
        "carries": pl.Int32,
        "targets": pl.Int32,
        "receptions": pl.Int32,
        "receiving_yards": pl.Int32,
        "receiving_air_yards": pl.Int32,
        "receiving_tds": pl.Int32,
        "target_share": pl.Float64,
        "air_yards_share": pl.Float64,
    },
    SNAP_COUNTS: {
        "season": pl.Int32,
        "week": pl.Int32,
        "game_id": pl.String,
        "pfr_player_id": pl.String,
        "team": pl.String,
        "opponent": pl.String,
        "offense_snaps": pl.Int32,
        "offense_pct": pl.Float64,
    },
    WEEKLY_ROSTERS: {
        "season": pl.Int32,
        "week": pl.Int32,
        "team": pl.String,
        "gsis_id": pl.String,
        "status": pl.String,
    },
    INJURIES: {
        "season": pl.Int32,
        "week": pl.Int32,
        "team": pl.String,
        "gsis_id": pl.String,
        "report_status": pl.String,
        "practice_status": pl.String,
    },
}

UNIQUE_KEYS: dict[str, tuple[str, ...]] = {
    SCHEDULES: ("game_id",),
    PLAYERS: ("gsis_id",),
    PLAYER_STATS: ("game_id", "player_id"),
    SNAP_COUNTS: ("game_id", "pfr_player_id"),
    WEEKLY_ROSTERS: ("season", "week", "team", "gsis_id"),
    INJURIES: ("season", "week", "gsis_id"),
}
# Weekly rosters list a few players before they get an ID. Nothing can be joined to them.
MAY_LACK_ID = {WEEKLY_ROSTERS: "gsis_id"}


# Player stats use a franchise's current code for every season, while schedules and snap
# counts use the code of the time. Use the current one everywhere, so a team keeps its
# history when it moves.
TEAM_COLUMNS = ("team", "opponent_team", "opponent", "home_team", "away_team", "latest_team")
CURRENT_TEAM_CODES = {"OAK": "LV", "SD": "LAC", "STL": "LA"}


class SchemaError(ValueError):
    """An nflverse dataset does not look the way this project expects."""


def configure() -> None:
    """Prepare ``nflreadpy``. Call once per process, before any download.

    Certificates are checked against the operating system's store, because antivirus
    HTTPS scanning adds a root that the bundled list lacks. The library cache is off: it
    would serve data up to 24 hours old to a scheduled refresh.
    """
    truststore.inject_into_ssl()
    update_config(cache_mode="off")


def fetch(dataset: str, season: int | None) -> pl.DataFrame:
    """Download one nflverse dataset, unmodified."""
    if dataset == SCHEDULES:
        return nflreadpy.load_schedules()
    if dataset == PLAYERS:
        return nflreadpy.load_players()
    if season is None:
        raise ValueError(f"{dataset} needs a season")
    if dataset == PLAYER_STATS:
        return nflreadpy.load_player_stats(season)
    if dataset == SNAP_COUNTS:
        return nflreadpy.load_snap_counts(season)
    if dataset == WEEKLY_ROSTERS:
        return nflreadpy.load_rosters_weekly(season)
    if dataset == INJURIES:
        return nflreadpy.load_injuries(season)
    raise ValueError(f"unknown dataset: {dataset}")


def check_schema(dataset: str, data: pl.DataFrame) -> pl.DataFrame:
    """Return the required columns with fixed types and team codes, or raise ``SchemaError``."""
    required = REQUIRED_COLUMNS[dataset]
    missing = [c for c in required if c not in data.columns]
    if missing:
        raise SchemaError(f"{dataset}: missing columns {missing}")
    if data.is_empty():
        raise SchemaError(f"{dataset}: no rows")
    try:
        checked = data.select(pl.col(c).cast(t) for c, t in required.items()).with_columns(
            pl.col(c).replace(CURRENT_TEAM_CODES) for c in TEAM_COLUMNS if c in required
        )
    except pl.exceptions.PolarsError as exc:
        raise SchemaError(f"{dataset}: unexpected column type: {exc}") from exc
    if dataset in MAY_LACK_ID:
        checked = checked.drop_nulls(MAY_LACK_ID[dataset])
    keys = UNIQUE_KEYS[dataset]
    for key in keys:
        if checked[key].null_count():
            raise SchemaError(f"{dataset}: null values in key column {key}")
    if checked.select(keys).is_duplicated().any():
        raise SchemaError(f"{dataset}: duplicate rows for key {keys}")
    return checked
