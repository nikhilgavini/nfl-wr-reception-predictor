"""Compare candidate feature groups. Reproduces the numbers in docs/features.md.

Usage: ``uv run python scripts/screen_features.py`` after ``wr-props ingest``.

Each selected group is dropped from the production features, and each rejected candidate is
added to them. A model of the reception count is then refitted walk-forward. Only seasons up
to LAST_SEASON are read, so the later ones stay untouched for the Phase 3 backtest. Lower
Poisson deviance is better.
"""

import argparse
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import polars as pl
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.impute import SimpleImputer
from sklearn.linear_model import PoissonRegressor
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from wr_props.db import store
from wr_props.features.builder import FEATURE_COLUMNS, build_features, played_targets
from wr_props.features.rolling import SEASON, Stat, as_of, rolling_state

LAST_SEASON = 2022
VALIDATION_SEASONS = (2019, 2020, 2021, 2022)
W = ("l3", "l5", SEASON)
RAW = ("receiving_yards_after_catch", "receiving_first_downs", "receiving_epa", "completions")
RAW_TEAM = ("completions", "passing_epa", "passing_yards")


def names(*stems: str, windows: tuple[str, ...] = W) -> list[str]:
    return [f"{s}_{w}" for s in stems for w in windows]


# Every production feature belongs to exactly one of these groups.
SELECTED: dict[str, list[str]] = {
    "receptions mean, L3/L5/season": names("receptions"),
    "targets mean, L3/L5/season": names("targets"),
    "receptions and targets sd": names("receptions_sd", "targets_sd"),
    "catch rate": names("catch_rate"),
    "target share, L3/L5/season": names("target_share"),
    "air-yards share": names("air_yards_share"),
    "snap share, L3/L5/season": names("snap_share"),
    "snap share, last game": ["snap_share_l1"],
    "last 10 games": names("receptions", "targets", "target_share", "snap_share", windows=("l10",)),
    "days since last game": ["days_since_game"],
    "home, rest": ["is_home", "rest_days"],
    "spread, total": ["team_spread", "total_line"],
    "opponent vs WRs": names("opp_wr_receptions", "opp_wr_targets", windows=("l5", SEASON)),
    "opponent attempts faced": names("opp_pass_attempts", windows=("l5", SEASON)),
    "team volume": names("team_plays", "team_pass_attempts", windows=("l5", SEASON)),
}
REJECTED: dict[str, list[str]] = {
    "last-game targets, receptions": ["x_targets_l1", "x_receptions_l1"],
    "implied team total": ["x_implied_total"],
    "season games played": ["x_season_games"],
    "aDOT": names("x_adot"),
    "receiving yards": names("x_yards"),
    "TDs, first downs, YAC, EPA": names("x_tds", "x_first_downs", "x_yac", "x_epa"),
    "new team": ["x_new_team"],
    "experience": ["x_experience"],
    "week, postseason": ["week", "x_is_post"],
    "team pass rate": names("x_team_pass_rate", windows=("l5", SEASON)),
    "team passing quality": names("x_team_epa", "x_team_comp_rate", "x_team_ypa", windows=("l5",)),
    "opponent catch rate": names("x_opp_wr_catch_rate", windows=("l5", SEASON)),
    "opponent plays faced": names("x_opp_plays", windows=("l5", SEASON)),
    "QB change": ["x_qb_changed"],
    "dome, division game": ["x_is_dome", "x_div_game"],
}


def raw(data_dir: Path, dataset: str, season: str) -> pl.DataFrame:
    return pl.read_parquet(max((data_dir / "raw" / dataset / season).glob("*.parquet")))


def load(data_dir: Path) -> pl.DataFrame:
    """Return production features, rejected candidates (``x_``) and receptions (``y``)."""
    with store.connect(data_dir / store.DB_FILENAME, read_only=True) as con:
        games, player_games, team_games = (
            con.sql(f"SELECT * FROM {table} WHERE season <= {LAST_SEASON}").pl()
            for table in ("games", "player_games", "team_games")
        )
        players = con.sql("SELECT player_id, rookie_season FROM players").pl()
    rows = build_features(played_targets(player_games), games, player_games, team_games)
    stats = pl.concat(
        raw(data_dir, "player_stats", str(s)).select(
            "game_id", "player_id", "team", *{*RAW, *RAW_TEAM}
        )
        for s in range(2016, LAST_SEASON + 1)
    )
    games = games.join(
        raw(data_dir, "schedules", "all").select(
            "game_id", "home_qb_id", "away_qb_id", "roof", "div_game"
        ),
        on="game_id",
        validate="1:1",
    )
    kickoffs = games.select("game_id", "kickoff_utc")
    wr = (
        player_games.join(kickoffs, on="game_id")
        .join(stats.select("game_id", "player_id", *RAW), on=["game_id", "player_id"], how="left")
        .with_columns(pl.col(RAW).fill_null(0))
        .sort("player_id", "kickoff_utc")
    )
    starters = pl.concat(
        games.select("game_id", team=f"{side}_team", qb=f"{side}_qb_id")
        for side in ("home", "away")
    )
    allowed = wr.group_by("game_id", "opponent").agg(
        pl.col("targets").sum().alias("wr_targets"),
        pl.col("receptions").sum().alias("wr_receptions"),
    )
    team = (
        team_games.join(kickoffs, on="game_id")
        .join(stats.group_by("game_id", "team").agg(pl.col(RAW_TEAM).sum()), on=["game_id", "team"])
        .join(starters, on=["game_id", "team"])
        .join(allowed, on=["game_id", "opponent"], how="left")
        .with_columns(dropbacks=pl.col("pass_attempts") + pl.col("sacks"))
        .with_columns(plays=pl.col("dropbacks") + pl.col("carries"))
        .sort("team", "kickoff_utc")
    )
    recent = ("l5", SEASON)
    per_wr = {
        "targets": Stat("targets", windows=("l1",)),
        "receptions": Stat("receptions", windows=("l1",)),
        "adot": Stat("receiving_air_yards", "targets"),
        "yards": Stat("receiving_yards"),
        "tds": Stat("receiving_tds"),
        "first_downs": Stat("receiving_first_downs"),
        "yac": Stat("receiving_yards_after_catch", "receptions"),
        "epa": Stat("receiving_epa"),
    }
    per_offense = {
        "pass_rate": Stat("dropbacks", "plays", recent),
        "epa": Stat("passing_epa", "dropbacks", recent),
        "comp_rate": Stat("completions", "pass_attempts", recent),
        "ypa": Stat("passing_yards", "pass_attempts", recent),
    }
    per_defense = {
        "wr_catch_rate": Stat("wr_receptions", "wr_targets", recent),
        "plays": Stat("plays", windows=recent),
    }
    for source, entity, per, prefix in (
        (wr, "player_id", per_wr, "x_"),
        (team, "team", per_offense, "x_team_"),
        (team, "opponent", per_defense, "x_opp_"),
    ):
        rows = as_of(rows, rolling_state(source, entity, per), entity, prefix=prefix)
    lagged = wr.select(
        "game_id",
        "player_id",
        x_new_team=(pl.col("team") != pl.col("team").shift(1).over("player_id")).cast(pl.Int8),
        x_season_games=pl.int_range(pl.len()).over("player_id", "season"),
        y="receptions",
    )
    qb = team.select(
        "game_id",
        "team",
        x_qb_changed=(pl.col("qb") != pl.col("qb").shift(1).over("team")).cast(pl.Int8),
    )
    return (
        rows.join(lagged, on=["game_id", "player_id"], validate="1:1")
        .join(qb, on=["game_id", "team"])
        .join(players, on="player_id")
        .join(games.select("game_id", "game_type", "roof", "div_game"), on="game_id")
        .with_columns(
            x_is_post=(pl.col("game_type") != "REG").cast(pl.Int8),
            x_is_dome=pl.col("roof").is_in(["dome", "closed"]).cast(pl.Int8),
            x_div_game="div_game",
            x_experience=pl.col("season") - pl.col("rookie_season"),
            x_implied_total=(pl.col("total_line") + pl.col("team_spread")) / 2,
        )
        .sort("kickoff_utc", "game_id", "player_id")
    )


def deviances(job: tuple[str, pl.DataFrame, list[str]]) -> np.ndarray:
    """Return per-game Poisson deviance over all validation seasons for one model and set."""
    kind, rows, columns = job
    out = []
    for season in VALIDATION_SEASONS:
        train, test = (
            rows.filter(pl.col("season") < season),
            rows.filter(pl.col("season") == season),
        )
        x, x_test = (d.select(pl.col(columns).cast(pl.Float64)).to_numpy() for d in (train, test))
        y, y_test = train["y"].to_numpy(), test["y"].to_numpy()
        if kind == "boosted":
            model = HistGradientBoostingRegressor(
                loss="poisson", learning_rate=0.05, max_iter=150, max_leaf_nodes=8,
                min_samples_leaf=100, l2_regularization=10, early_stopping=False,
            )  # fmt: skip
        else:
            model = make_pipeline(
                SimpleImputer(add_indicator=True), StandardScaler(),
                PoissonRegressor(alpha=0.01, max_iter=1000),
            )  # fmt: skip
        mean = np.clip(model.fit(x, y).predict(x_test), 1e-3, None)
        ratio = np.where(y_test > 0, y_test / mean, 1)
        out.append(2 * (y_test * np.log(ratio) - (y_test - mean)))
    return np.concatenate(out)


def compare(new: np.ndarray, old: np.ndarray, clusters: np.ndarray) -> tuple[float, float]:
    """Return the mean change x1000 and its standard error, clustered by game."""
    diff = new - old
    _, index = np.unique(clusters, return_inverse=True)
    sums = np.bincount(index, weights=diff - diff.mean())
    return 1000 * diff.mean(), 1000 * float(np.sqrt((sums**2).sum())) / len(diff)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--workers", type=int, default=6)
    args = parser.parse_args()
    rows = load(args.data_dir)
    reference = list(FEATURE_COLUMNS)
    grouped = [c for columns in SELECTED.values() for c in columns]
    if sorted(grouped) != sorted(reference):
        raise SystemExit(f"SELECTED is out of date: {set(grouped) ^ set(reference)}")

    def without(columns: list[str]) -> list[str]:
        return [c for c in reference if c not in columns]

    def ending(window: str) -> list[str]:
        return [c for c in reference if c.endswith(f"_{window}")]

    added = ("snap share, last game", "last 10 games", "days since last game")
    variants = {"reference": reference}
    variants |= {f"drop {name}": without(columns) for name, columns in SELECTED.items()}
    variants["drop all three groups added to the plan"] = without(
        [c for name in added for c in SELECTED[name]]
    )
    variants |= {f"drop every {w} column": without(ending(w)) for w in ("l3", "l5", "l10", SEASON)}
    variants["keep only receptions mean, L5"] = ["receptions_l5"]
    variants |= {f"add {name}": reference + columns for name, columns in REJECTED.items()}
    jobs = [(k, rows, cols) for cols in variants.values() for k in ("boosted", "linear")]
    with ProcessPoolExecutor(args.workers) as pool:
        results = list(pool.map(deviances, jobs))
    clusters = rows.filter(pl.col("season").is_in(VALIDATION_SEASONS))["game_id"].to_numpy()
    print(f"validation rows: {len(clusters)}, reference deviance: "
          f"boosted {results[0].mean():.4f}, linear {results[1].mean():.4f}")  # fmt: skip
    print("change in deviance x1000 vs. reference (+- standard error); positive = worse")
    for i, name in enumerate(variants):
        if name != "reference":
            tree, line = (compare(results[2 * i + k], results[k], clusters) for k in (0, 1))
            print(f"{name:42}{tree[0]:+8.2f} +- {tree[1]:4.2f}   {line[0]:+8.2f} +- {line[1]:4.2f}")


if __name__ == "__main__":
    main()
