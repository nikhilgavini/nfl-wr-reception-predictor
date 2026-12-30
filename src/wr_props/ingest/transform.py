"""Turn checked nflverse data into rows for the project tables."""

import polars as pl

from wr_props.ingest.nflverse import SchemaError

ZERO_COLUMNS = (
    "targets",
    "receptions",
    "receiving_yards",
    "receiving_air_yards",
    "receiving_tds",
    "target_share",
    "air_yards_share",
)


def build_games(schedules: pl.DataFrame) -> pl.DataFrame:
    """Build ``games`` rows. nflverse kickoffs are US Eastern; store them as UTC."""
    kickoff = (
        pl.concat_str("gameday", "gametime", separator=" ")
        .str.to_datetime("%Y-%m-%d %H:%M")
        .dt.replace_time_zone("America/New_York")
        .dt.convert_time_zone("UTC")
        .dt.replace_time_zone(None)
    )
    return schedules.select(
        "season",
        "week",
        "game_id",
        "game_type",
        kickoff.alias("kickoff_utc"),
        "home_team",
        "away_team",
        "home_score",
        "away_score",
        (pl.col("location") == "Neutral").alias("neutral_site"),
        "home_rest",
        "away_rest",
        "spread_line",
        "total_line",
    )


def check_matchups(rows: pl.DataFrame, games: pl.DataFrame) -> None:
    """Raise ``SchemaError`` if a player or team row disagrees with the schedule."""
    keys = ["season", "week", "game_id", "team", "opponent"]
    home = games.select(*keys[:3], team="home_team", opponent="away_team")
    away = games.select(*keys[:3], team="away_team", opponent="home_team")
    wrong = rows.join(pl.concat([home, away]), on=keys, how="anti")
    if wrong.height:
        example = wrong.select(keys).row(0)
        raise SchemaError(f"{wrong.height} rows do not match the schedule, e.g. {example}")


def build_players(players: pl.DataFrame) -> pl.DataFrame:
    """Build ``players`` rows: everyone whose primary nflverse position is WR."""
    return players.filter(pl.col("position") == "WR").select(
        pl.col("gsis_id").alias("player_id"),
        "pfr_id",
        pl.col("display_name").alias("name"),
        "position",
        "latest_team",
        "status",
        "rookie_season",
        "last_season",
    )


def build_weekly_status(rows: pl.DataFrame, wr_players: pl.DataFrame) -> pl.DataFrame:
    """Return the WR rows of a weekly roster or injury report, keyed by ``player_id``."""
    return rows.rename({"gsis_id": "player_id"}).join(
        wr_players.select("player_id"), on="player_id", how="semi"
    )


def build_team_games(stats: pl.DataFrame) -> pl.DataFrame:
    """Build one row per team per game by adding up all its players, whatever their position."""
    return (
        stats.group_by(
            "season", "week", "game_id", "team", pl.col("opponent_team").alias("opponent")
        )
        .agg(
            pl.col("attempts").sum().alias("pass_attempts"),
            pl.col("sacks_suffered").sum().alias("sacks"),
            pl.col("carries").sum(),
            pl.col("targets").sum(),
            pl.col("passing_air_yards").sum().alias("air_yards"),
        )
        .sort("season", "week", "game_id", "team")
    )


def build_player_games(
    wr_players: pl.DataFrame, stats: pl.DataFrame, snaps: pl.DataFrame
) -> pl.DataFrame:
    """Build one row per WR per game in which the WR played on offense.

    Player stats omit WRs who played but recorded nothing, so those games are added from
    snap counts with zeros. That is done only for games that have stats at all: otherwise
    snap counts published before the box score would become false zeros. Special-teams-only
    appearances are dropped.
    """
    wr_stats = (
        stats.join(wr_players.select("player_id"), on="player_id", how="semi")
        .rename({"opponent_team": "opponent"})
        .drop("attempts", "sacks_suffered", "passing_air_yards", "carries")
    )
    wr_snaps = snaps.join(
        wr_players.drop_nulls("pfr_id").select("player_id", pl.col("pfr_id")),
        left_on="pfr_player_id",
        right_on="pfr_id",
        how="inner",
    )
    recorded = wr_stats.join(
        wr_snaps.select("game_id", "player_id", "offense_snaps", "offense_pct"),
        on=["game_id", "player_id"],
        how="left",
    ).with_columns(has_stat_row=pl.lit(True))
    restored = (
        wr_snaps.filter(pl.col("offense_snaps") > 0)
        .join(stats.select("game_id").unique(), on="game_id", how="semi")
        .join(wr_stats, on=["game_id", "player_id"], how="anti")
        .with_columns(
            *(pl.lit(0, dtype=wr_stats.schema[c]).alias(c) for c in ZERO_COLUMNS),
            has_stat_row=pl.lit(False),
        )
        .select(recorded.columns)
    )
    # A null snap count means "not published yet", so keep the row until it is known.
    special_teams_only = (pl.col("offense_snaps") == 0) & (pl.col("targets") == 0)
    return (
        pl.concat([recorded, restored])
        .filter(special_teams_only.fill_null(False).not_())
        .sort("season", "week", "game_id", "player_id")
    )
