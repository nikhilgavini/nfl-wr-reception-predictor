"""Rolling statistics that can only see games before a target game.

Two steps keep features leak-free. ``rolling_state`` describes an entity (a WR, an offense
or a defense) as of the end of each game it played. ``as_of`` then gives each target game
the latest state from a game that kicked off strictly earlier. Past and upcoming games take
the same path, so training and live features cannot drift apart.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import polars as pl

LAST_N = {"l1": 1, "l3": 3, "l5": 5, "l10": 10}
SEASON = "season"  # season to date; "sd" columns are standard deviations


@dataclass(frozen=True)
class Stat:
    """A statistic pooled over a window: ``sum(total) / sum(per)``, or the mean per game.

    Pooling gives a 10-target game more say in the catch rate than a 1-target game.
    """

    total: str
    per: str | None = None
    windows: Sequence[str] = ("l3", "l5", SEASON)
    spread: bool = False  # also add the sample standard deviation; only for per-game means


def _window_sum(value: pl.Expr, window: str, entity: str) -> pl.Expr:
    value = value.fill_null(0)
    if window == SEASON:
        return value.cum_sum().over(entity, "season")
    return value.rolling_sum(LAST_N[window], min_samples=1).over(entity)


def rolling_state(rows: pl.DataFrame, entity: str, stats: Mapping[str, Stat]) -> pl.DataFrame:
    """Return one row per entity per game, with each window ending at and including that game.

    ``rows`` needs ``entity``, ``season`` and ``kickoff_utc``. Columns are ``<name>_<window>``
    and ``<name>_sd_<window>``. A window without data is null, never zero.
    """
    columns: list[pl.Expr] = []
    for name, stat in stats.items():
        total = pl.col(stat.total)
        weight = total.is_not_null().cast(pl.Int64) if stat.per is None else pl.col(stat.per)
        for window in stat.windows:
            x = _window_sum(total, window, entity)
            n = _window_sum(weight, window, entity)
            columns.append(pl.when(n > 0).then(x / n).alias(f"{name}_{window}"))
            if stat.spread:
                squares = _window_sum(total * total, window, entity)
                variance = (squares - x * x / n) / (n - 1)
                columns.append(
                    pl.when(n > 1).then(variance.clip(0).sqrt()).alias(f"{name}_sd_{window}")
                )
    return rows.sort(entity, "kickoff_utc").select(
        entity,
        "kickoff_utc",
        pl.col("season").alias("state_season"),
        pl.col("kickoff_utc").alias("last_kickoff"),
        *columns,
    )


def as_of(
    targets: pl.DataFrame, state: pl.DataFrame, entity: str, *, prefix: str = "", on: str = ""
) -> pl.DataFrame:
    """Add to each target the entity's state from its last game before ``kickoff_utc``.

    ``on`` is the target column that holds the entity, if its name differs. Season-to-date
    values are blanked when that last game belongs to an earlier season.
    """
    on = on or entity
    values = [c for c in state.columns if c not in (entity, "kickoff_utc", "state_season")]
    # Rename before joining, so two states with the same column never overwrite each other.
    state = state.rename({entity: on} | {c: prefix + c for c in values})
    joined = targets.sort("kickoff_utc").join_asof(
        state.sort("kickoff_utc"),
        on="kickoff_utc",
        by=on,
        strategy="backward",
        allow_exact_matches=False,
        check_sortedness=False,
    )
    same_season = pl.col("state_season") == pl.col("season")
    seasonal = [prefix + c for c in values if c.endswith(f"_{SEASON}")]
    return joined.with_columns(
        pl.when(same_season).then(pl.col(c)).alias(c) for c in seasonal
    ).drop("state_season")
