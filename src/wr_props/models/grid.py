"""Training rows: one per past WR game and synthetic half-point line.

nflverse has no historical sportsbook lines, so the lines are made up from pre-game data. They
exist only in memory and are never written to ``reception_lines``, so they cannot be mistaken
for real ones.
"""

from collections.abc import Sequence

import numpy as np
import polars as pl

from wr_props.features.builder import FEATURE_COLUMNS, KEYS
from wr_props.features.rolling import as_of
from wr_props.ingest.lines import MAX_LINE, MIN_LINE

OFFSETS = (-3, -2, -1, 0, 1, 2, 3)
RECENT_GAMES = 10
# Stands in for the average of a WR with no earlier game. Debuts averaged 0.7 in 2017-2018.
DEBUT_AVERAGE = 0.7

# All of these rise with the line, which lets the boosted model be constrained to be monotonic.
LINE_COLUMNS = ("line", "line_gap", "line_log_ratio")
# Column order of the model matrix, saved with every model as its manifest. The five-game
# averages made over/under predictions worse (docs/models.md), so only the dashboard uses them.
MODEL_COLUMNS: tuple[str, ...] = (
    *(c for c in FEATURE_COLUMNS if not c.endswith("_l5")),
    *LINE_COLUMNS,
)


def add_recent_receptions(
    rows: pl.DataFrame, player_games: pl.DataFrame, games: pl.DataFrame
) -> pl.DataFrame:
    """Add ``recent``: receptions in up to 10 games that kicked off before each row's game."""
    history = (
        player_games.join(games.select("game_id", "kickoff_utc"), on="game_id")
        .sort("player_id", "kickoff_utc")
        .select(
            "player_id",
            "kickoff_utc",
            state_season="season",
            recent=pl.concat_list(
                pl.col("receptions").shift(i).over("player_id") for i in range(RECENT_GAMES)
            ).list.drop_nulls(),
        )
    )
    return as_of(rows, history, "player_id")


def played_rows(
    features: pl.DataFrame, player_games: pl.DataFrame, games: pl.DataFrame
) -> pl.DataFrame:
    """Return the feature rows of games already played, with ``receptions`` and ``recent``."""
    labels = player_games.select("game_id", "player_id", "receptions")
    rows = features.join(labels, on=["game_id", "player_id"], validate="1:1")
    if rows.height != player_games.height:
        raise ValueError(
            f"{player_games.height - rows.height} player games have no features; "
            "run `wr-props features`"
        )
    return add_recent_receptions(rows, player_games, games).sort("kickoff_utc", *KEYS)


def lagged_average() -> pl.Expr:
    """Return the average the lines are placed around: the last 10 games before this one."""
    return pl.col("receptions_l10").fill_null(DEBUT_AVERAGE)


def headline_line() -> pl.Expr:
    """Return the half-point nearest the lagged average. A whole-number average rounds up."""
    return (lagged_average().floor() + 0.5).clip(MIN_LINE, MAX_LINE)


def add_line_features(rows: pl.DataFrame) -> pl.DataFrame:
    """Add the features that depend on ``line``. Training and live scoring both use this."""
    return rows.with_columns(
        line_gap=pl.col("line") - pl.col("receptions_l10"),
        # One catch matters more to a WR who averages 1 than to one who averages 7.
        line_log_ratio=(pl.col("line") / (lagged_average() + 0.5)).log(),
    )


def build_grid(rows: pl.DataFrame) -> pl.DataFrame:
    """Return one row per game and line, with ``y_over``, ``weight`` and ``is_headline``.

    The weights of one WR game total 1, so games with more lines do not count for more.
    """
    lines = pl.concat_list(pl.col("headline") + offset for offset in OFFSETS)
    grid = (
        rows.with_columns(headline=headline_line())
        .with_columns(line=lines)
        .explode("line")
        .filter(pl.col("line").is_between(MIN_LINE, MAX_LINE))
        .with_columns(
            y_over=(pl.col("receptions") > pl.col("line")).cast(pl.Int8),
            is_headline=pl.col("line") == pl.col("headline"),
            weight=1 / pl.len().over("game_id", "player_id"),
        )
        .drop("headline")
    )
    return add_line_features(grid)


def full_line_range(rows: pl.DataFrame) -> pl.DataFrame:
    """Repeat each row at every supported half-point line, in rising order."""
    lines = np.arange(MIN_LINE, MAX_LINE + 1).tolist()
    return add_line_features(rows.with_columns(line=pl.lit(lines)).explode("line"))


def model_matrix(rows: pl.DataFrame, columns: Sequence[str] = MODEL_COLUMNS) -> np.ndarray:
    """Return ``columns`` in order as floats, with unknown values as NaN."""
    return rows.select(pl.col(columns).cast(pl.Float64)).to_numpy()
