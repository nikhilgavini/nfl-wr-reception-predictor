"""Tests for the feature builder: hand-computed values and proof that nothing leaks."""

import math
import random
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import polars as pl
import pytest
from polars.testing import assert_frame_equal

from wr_props.cli import main
from wr_props.db import store
from wr_props.features.builder import (
    FEATURE_COLUMNS,
    build_features,
    played_targets,
    upcoming_targets,
)
from wr_props.features.pipeline import run_features

Tables = dict[str, pl.DataFrame]
STAMP = {"source": "test", "run_timestamp": datetime(2024, 1, 1)}


def game(season: int, week: int, home: str, away: str, **changes: Any) -> dict[str, Any]:
    row = {
        "season": season,
        "week": week,
        "game_id": f"{season}_{week:02}_{away}_{home}",
        "game_type": "REG",
        "kickoff_utc": datetime(season, 9, 1, 17) + timedelta(weeks=week),
        "home_team": home,
        "away_team": away,
        "home_score": 20,
        "away_score": 17,
        "neutral_site": False,
        "home_rest": 7,
        "away_rest": 10,
        "spread_line": 3.0,
        "total_line": 44.5,
    }
    return row | changes | STAMP


def wr_game(
    of: dict[str, Any], player: str, team: str, targets: int, receptions: int, snaps: float
) -> dict[str, Any]:
    home, away = of["home_team"], of["away_team"]
    return {
        **{k: of[k] for k in ("season", "week", "game_id")},
        "player_id": player,
        "team": team,
        "opponent": away if team == home else home,
        "targets": targets,
        "receptions": receptions,
        "receiving_yards": 10 * receptions,
        "receiving_air_yards": 8 * targets,
        "receiving_tds": 0,
        "target_share": None,
        "air_yards_share": None,
        "offense_snaps": round(60 * snaps),
        "offense_pct": snaps,
        "has_stat_row": True,
        **STAMP,
    }


def team_game(of: dict[str, Any], team: str, attempts: int, targets: int) -> dict[str, Any]:
    home, away = of["home_team"], of["away_team"]
    return {
        **{k: of[k] for k in ("season", "week", "game_id")},
        "team": team,
        "opponent": away if team == home else home,
        "pass_attempts": attempts,
        "sacks": 2,
        "carries": 25,
        "targets": targets,
        "air_yards": 200,
        **STAMP,
    }


def build(tables: Tables, targets: pl.DataFrame | None = None) -> pl.DataFrame:
    if targets is None:
        targets = played_targets(tables["player_games"])
    return build_features(targets, tables["games"], tables["player_games"], tables["team_games"])


@pytest.fixture
def small() -> Tables:
    """One WR: a 2023 finale, then three 2024 games, the last after a move from AAA to CCC."""
    g = [
        game(2023, 18, "AAA", "BBB"),
        game(2024, 1, "BBB", "AAA"),
        game(2024, 2, "AAA", "CCC", neutral_site=True),
        game(2024, 4, "BBB", "CCC", spread_line=-6.5),
    ]
    return {
        "games": pl.DataFrame(g),
        "player_games": pl.DataFrame(
            [
                wr_game(g[0], "p", "AAA", 10, 8, 0.9),
                wr_game(g[1], "p", "AAA", 4, 1, 0.5),
                wr_game(g[1], "other", "AAA", 6, 5, 0.8),
                wr_game(g[2], "p", "AAA", 0, 0, 0.2),
                wr_game(g[3], "p", "CCC", 9, 9, 1.0),
            ]
        ),
        "team_games": pl.DataFrame(
            [
                team_game(g[0], "AAA", 40, 38),
                team_game(g[0], "BBB", 30, 29),
                team_game(g[1], "AAA", 34, 32),
                team_game(g[1], "BBB", 20, 19),
                team_game(g[2], "AAA", 30, 30),
                team_game(g[2], "CCC", 50, 48),
                team_game(g[3], "BBB", 33, 33),
                team_game(g[3], "CCC", 36, 35),
            ]
        ),
    }


def test_hand_computed_features(small: Tables) -> None:
    rows = {r["game_id"]: r for r in build(small).filter(player_id="p").to_dicts()}
    last = rows["2024_04_CCC_BBB"]
    expected = {
        # Games before it: 8 of 10, 1 of 4, 0 of 0. Only the last two are from 2024.
        "receptions_l3": 3.0,
        "receptions_season": 0.5,
        "targets_l10": 14 / 3,
        "receptions_sd_l3": math.sqrt(19),
        "receptions_sd_season": math.sqrt(0.5),
        "catch_rate_l5": 9 / 14,
        "catch_rate_season": 1 / 4,
        "target_share_l3": 14 / (38 + 32 + 30),
        "target_share_season": 4 / (32 + 30),
        "air_yards_share_l3": 8 * 14 / 600,
        "snap_share_l1": 0.2,
        "snap_share_season": 0.35,
        "days_since_game": 14,
        # CCC, the new team, has played once: 50 attempts, 2 sacks, 25 carries.
        "team_plays_season": 77.0,
        "team_pass_attempts_l5": 50.0,
        # BBB has faced AAA twice: 10 WR targets in 2023, then 4 + 6 in 2024.
        "opp_pass_attempts_l5": 37.0,
        "opp_pass_attempts_season": 34.0,
        "opp_wr_targets_l5": 10.0,
        "opp_wr_receptions_l5": 7.0,
        "opp_wr_receptions_season": 6.0,
        # CCC is away and favored by 6.5.
        "is_home": 0,
        "rest_days": 10,
        "team_spread": 6.5,
        "total_line": 44.5,
    }
    assert {k: last[k] for k in expected} == pytest.approx(expected)
    assert rows["2024_02_CCC_AAA"]["is_home"] == 0  # neutral site
    assert rows["2023_18_BBB_AAA"]["is_home"] == 1


def test_unknown_history_is_null_not_zero(small: Tables) -> None:
    rows = build(small).filter(player_id="p").sort("kickoff_utc").to_dicts()
    debut, opener = rows[0], rows[1]
    history = [c for c in FEATURE_COLUMNS if c.rsplit("_", 1)[-1] in ("l1", "l3", "l5", "l10")]
    assert all(debut[c] is None for c in [*history, "days_since_game"])
    # A season opener keeps last season's form but has no season-to-date values.
    assert opener["receptions_l3"] == 8.0
    assert all(opener[c] is None for c in FEATURE_COLUMNS if c.endswith("_season"))
    assert opener["receptions_sd_l3"] is None  # one game has no spread


@pytest.fixture(scope="module")
def league() -> Tables:
    """Two seasons of random results for four teams with three WRs each."""
    rng = random.Random(7)
    pairs = ["AAA BBB CCC DDD", "CCC AAA DDD BBB", "DDD AAA BBB CCC"]
    games, players, teams = [], [], []
    for season in (2023, 2024):
        for week in range(1, 9):
            a, b, c, d = pairs[week % 3].split()
            for home, away in ((a, b), (c, d)):
                g = game(season, week, home, away, spread_line=rng.randint(-9, 9) + 0.5)
                games.append(g)
                for team in (home, away):
                    teams.append(team_game(g, team, rng.randint(20, 45), 30))
                    for n in range(3):
                        if rng.random() < 0.8:
                            targets = rng.randint(0, 12)
                            caught = rng.randint(0, targets)
                            players.append(
                                wr_game(g, f"{team}{n}", team, targets, caught, rng.random())
                            )
    return {
        "games": pl.DataFrame(games),
        "player_games": pl.DataFrame(players),
        "team_games": pl.DataFrame(teams),
    }


@pytest.mark.parametrize(("season", "week"), [(2023, 1), (2023, 5), (2024, 1), (2024, 6)])
def test_target_and_future_stats_never_change_features(
    league: Tables, season: int, week: int
) -> None:
    not_before = (pl.col("season") > season) | (
        (pl.col("season") == season) & (pl.col("week") >= week)
    )
    stats = {
        "games": ["home_score", "away_score"],
        "player_games": [
            "targets", "receptions", "receiving_yards", "receiving_air_yards",
            "receiving_tds", "offense_snaps", "offense_pct",
        ],
        "team_games": ["pass_attempts", "sacks", "carries", "targets", "air_yards"],
    }  # fmt: skip
    changed = {
        name: league[name].with_columns(
            pl.when(not_before).then(pl.col(c) * 7 + 100).otherwise(pl.col(c)).alias(c)
            for c in columns
        )
        for name, columns in stats.items()
    }
    before = build(league).filter(season=season, week=week)
    assert before.height > 0
    assert_frame_equal(before, build(changed).filter(season=season, week=week), check_exact=True)
    # The same change must reach later games, or this test would prove nothing.
    later = (pl.col("season") == season) & (pl.col("week") == week + 1)
    assert not build(league).filter(later).equals(build(changed).filter(later))


def test_upcoming_game_gets_the_same_features_as_once_played(league: Tables) -> None:
    last = (pl.col("season") == 2024) & (pl.col("week") == 8)
    trained = build(league).filter(last)
    live = {
        "games": league["games"].with_columns(
            pl.when(~last).then(pl.col(c)).alias(c) for c in ("home_score", "away_score")
        ),
        "player_games": league["player_games"].filter(~last),
        "team_games": league["team_games"].filter(~last),
    }
    targets = played_targets(league["player_games"].filter(last))
    assert_frame_equal(trained, build(live, targets), check_exact=True)


def test_rows_in_any_order_give_the_same_features(league: Tables) -> None:
    shuffled = {name: t.sample(fraction=1, shuffle=True, seed=1) for name, t in league.items()}
    assert_frame_equal(build(league), build(shuffled), check_exact=True)


def wr(player_id: str, team: str, status: str = "ACT", last_season: int = 2024) -> dict[str, Any]:
    return {
        "player_id": player_id,
        "pfr_id": None,
        "name": player_id,
        "position": "WR",
        "latest_team": team,
        "status": status,
        "rookie_season": 2020,
        "last_season": last_season,
        **STAMP,
    }


ROSTER = {
    "season": pl.Int32,
    "week": pl.Int32,
    "team": pl.String,
    "player_id": pl.String,
    "status": pl.String,
}


def test_upcoming_targets_are_active_wrs_in_their_next_game() -> None:
    unplayed = {"home_score": None, "away_score": None}
    games = pl.DataFrame(
        [
            game(2024, 1, "AAA", "BBB"),
            game(2024, 2, "AAA", "CCC", **unplayed),
            game(2024, 3, "BBB", "AAA", **unplayed),
        ]
    )
    players = pl.DataFrame(
        [wr("a", "AAA"), wr("b", "BBB"), wr("hurt", "AAA", "RES"), wr("gone", "AAA", "ACT", 2019)]
    )
    none = pl.DataFrame(schema=ROSTER)
    rows = upcoming_targets(games, players, none).sort("player_id")
    assert rows.select("player_id", "week", "opponent").rows() == [("a", 2, "CCC"), ("b", 3, "AAA")]


def test_weekly_roster_overrides_the_player_list() -> None:
    unplayed = {"home_score": None, "away_score": None}
    games = pl.DataFrame(
        [game(2024, 2, "AAA", "CCC", **unplayed), game(2024, 3, "BBB", "AAA", **unplayed)]
    )
    players = pl.DataFrame(
        [wr("cut", "AAA"), wr("elevated", "AAA", "DEV"), wr("moved", "BBB"), wr("b", "BBB")]
    )
    # Week 2 has a roster for AAA only. BBB plays in week 3, so it still uses the player list.
    listed = [("cut", "INA"), ("elevated", "ACT"), ("moved", "ACT"), ("tight_end", "ACT")]
    rosters = pl.DataFrame([(2024, 2, "AAA", *row) for row in listed], ROSTER, orient="row")
    rows = upcoming_targets(games, players, rosters).sort("player_id")
    assert rows.select("player_id", "week", "team").rows() == [
        ("b", 3, "BBB"),
        ("elevated", 2, "AAA"),
        ("moved", 2, "AAA"),
    ]


def test_missing_team_totals_fail(small: Tables) -> None:
    small["team_games"] = small["team_games"].head(2)
    with pytest.raises(ValueError, match="team totals"):
        build(small)


def save(tables: Tables, data_dir: Path) -> None:
    with store.database(data_dir / store.DB_FILENAME).write() as con:
        for name, rows in tables.items():
            store.upsert(con, name, rows)


def test_run_features_saves_past_and_upcoming_once(small: Tables, tmp_path: Path) -> None:
    upcoming = game(2024, 5, "CCC", "AAA", home_score=None, away_score=None)
    small["games"] = pl.concat([small["games"], pl.DataFrame([upcoming])], how="vertical_relaxed")
    small["players"] = pl.DataFrame([wr("p", "CCC"), wr("other", "AAA", "RES")])
    save(small, tmp_path)
    first = run_features(tmp_path)
    assert first.row_counts == {"features": {"rows": 6, "upcoming": 1}}
    assert run_features(tmp_path).row_counts == first.row_counts
    with store.database(tmp_path / store.DB_FILENAME).read() as con:
        saved = con.execute("SELECT * FROM features").fetchall()
        columns = [c[0] for c in con.execute("DESCRIBE features").fetchall()]
        runs = con.execute("SELECT kind, status FROM runs").fetchall()
    assert len(saved) == 6
    assert set(FEATURE_COLUMNS) < set(columns)
    assert runs == [("features", "success")] * 2


def test_features_command_reports_failure(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["features", "--data-dir", str(tmp_path)]) == 1
    assert "ingest" in capsys.readouterr().err
    assert not (tmp_path / store.DB_FILENAME).exists()
