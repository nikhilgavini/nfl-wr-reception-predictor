"""The one feature builder, used for both training and live scoring.

docs/features.md explains why each feature is here and which ones were rejected.
"""

import polars as pl

from wr_props.features.rolling import SEASON, Stat, as_of, rolling_state

KEYS = ("season", "week", "game_id", "player_id")
CONTEXT = ("team", "opponent", "kickoff_utc")

FORM = ("l3", "l5", "l10", SEASON)
TEAM_FORM = ("l5", SEASON)

WR_STATS = {
    "receptions": Stat("receptions", windows=FORM),
    "targets": Stat("targets", windows=FORM),
    "catch_rate": Stat("receptions", "targets"),
    "target_share": Stat("targets", "team_targets", FORM),
    "air_yards_share": Stat("receiving_air_yards", "team_air_yards"),
    "snap_share": Stat("offense_pct", windows=("l1", *FORM)),
}
WR_SPREADS = {name: Stat(name, spread=True) for name in ("receptions", "targets")}
OFFENSE_STATS = {
    "plays": Stat("plays", windows=TEAM_FORM),
    "pass_attempts": Stat("pass_attempts", windows=TEAM_FORM),
}
DEFENSE_STATS = {
    "pass_attempts": Stat("pass_attempts", windows=TEAM_FORM),
    "wr_targets": Stat("wr_targets", windows=TEAM_FORM),
    "wr_receptions": Stat("wr_receptions", windows=TEAM_FORM),
}


def _names(stats: dict[str, Stat], prefix: str = "") -> list[str]:
    return [f"{prefix}{name}_{window}" for name, stat in stats.items() for window in stat.windows]


# The order is fixed: Phase 3 saves it as the model's feature manifest.
FEATURE_COLUMNS: tuple[str, ...] = (
    *_names(WR_STATS),
    *(f"{name}_sd_{window}" for name, stat in WR_SPREADS.items() for window in stat.windows),
    "days_since_game",
    *_names(OFFENSE_STATS, "team_"),
    *_names(DEFENSE_STATS, "opp_"),
    "is_home",
    "rest_days",
    "team_spread",
    "total_line",
)


def played_targets(player_games: pl.DataFrame) -> pl.DataFrame:
    """Return the games WRs have already played, as targets for ``build_features``."""
    return player_games.select(*KEYS, "team", "opponent")


def upcoming_targets(
    games: pl.DataFrame, players: pl.DataFrame, rosters: pl.DataFrame
) -> pl.DataFrame:
    """Return each active WR's next game that has no score yet.

    Later games are left out: their features would lack the games in between. "Active" is
    the roster status for that week, not a promise that the WR will play. A team without a
    roster for that week yet uses the player list instead. nflverse never clears that list's
    status for some former players, so there the WR must also be on a roster this season.
    """
    unplayed = games.filter(pl.col("home_score").is_null())
    columns = ("season", "week", "game_id", "kickoff_utc")
    sides = pl.concat(
        unplayed.select(*columns, team=f"{side}_team", opponent=f"{other}_team")
        for side, other in (("home", "away"), ("away", "home"))
    )
    next_games = sides.sort("kickoff_utc", "game_id").unique("team", keep="first")
    team_week = ["season", "week", "team"]
    listed = next_games.join(
        rosters.filter(pl.col("status") == "ACT").select(*team_week, "player_id"), on=team_week
    ).join(players, on="player_id", how="semi")
    active = players.filter(pl.col("status") == "ACT").select(
        "player_id", "last_season", team="latest_team"
    )
    unlisted = (
        next_games.join(rosters, on=team_week, how="anti")
        .join(active, on="team")
        .filter(pl.col("last_season") >= pl.col("season"))
        # A WR who just changed teams can still be on the old team's player list.
        .join(listed, on="player_id", how="anti")
    )
    return pl.concat(part.select(*KEYS, "team", "opponent") for part in (listed, unlisted))


def build_features(
    targets: pl.DataFrame,
    games: pl.DataFrame,
    player_games: pl.DataFrame,
    team_games: pl.DataFrame,
) -> pl.DataFrame:
    """Return keys, context and ``FEATURE_COLUMNS`` for each target (WR, game).

    Rolling values use only games that kicked off before the target game. A value that
    cannot be known yet, such as a debut's average, is null and never zero.
    """
    kickoffs = games.select("game_id", "kickoff_utc")
    team_totals = team_games.select(
        "game_id", "team", team_targets="targets", team_air_yards="air_yards"
    )
    wr = player_games.join(kickoffs, on="game_id").join(team_totals, on=["game_id", "team"])
    if wr.height != player_games.height:
        raise ValueError(
            f"{player_games.height - wr.height} player games lack a schedule or team totals; "
            "run `wr-props ingest` for all seasons"
        )
    allowed = wr.group_by("game_id", "opponent").agg(
        pl.col("targets").sum().alias("wr_targets"),
        pl.col("receptions").sum().alias("wr_receptions"),
    )
    # One row per offense per game; it also describes what the opposing defense faced.
    teams = (
        team_games.join(kickoffs, on="game_id")
        .join(allowed, on=["game_id", "opponent"], how="left")
        .with_columns(plays=pl.col("pass_attempts") + pl.col("sacks") + pl.col("carries"))
    )

    is_home_side = pl.col("team") == pl.col("home_team")
    rows = (
        targets.join(games.drop("season", "week"), on="game_id", validate="m:1")
        .with_columns(
            # At a neutral site nobody is at home.
            is_home=(is_home_side & ~pl.col("neutral_site")).cast(pl.Int32),
            rest_days=pl.when(is_home_side).then("home_rest").otherwise("away_rest"),
            # Positive means the WR's team is favored.
            team_spread=pl.when(is_home_side).then("spread_line").otherwise(-pl.col("spread_line")),
        )
        .select(*KEYS, *CONTEXT, "is_home", "rest_days", "team_spread", "total_line")
    )
    if rows.height != targets.height:
        raise ValueError(f"{targets.height - rows.height} targets are not in the schedule")

    # Spreads come from their own pass because they skip the 10-game window.
    form = rolling_state(wr, "player_id", WR_STATS)
    spread = rolling_state(wr, "player_id", WR_SPREADS).select(
        "player_id", "kickoff_utc", pl.selectors.contains("_sd_")
    )
    wr_state = form.join(spread, on=["player_id", "kickoff_utc"], validate="1:1")
    rows = as_of(rows, wr_state, "player_id").with_columns(
        days_since_game=(pl.col("kickoff_utc") - pl.col("last_kickoff")).dt.total_days()
    )
    rows = as_of(rows, rolling_state(teams, "team", OFFENSE_STATS), "team", prefix="team_")
    rows = as_of(rows, rolling_state(teams, "opponent", DEFENSE_STATS), "opponent", prefix="opp_")
    return rows.select(*KEYS, *CONTEXT, *FEATURE_COLUMNS).sort("kickoff_utc", *KEYS)
