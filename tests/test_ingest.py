"""Tests for ingestion and storage, using small synthetic datasets (no network)."""

import json
from datetime import datetime
from pathlib import Path
from typing import Any

import duckdb
import polars as pl
import pytest

from wr_props.db import store
from wr_props.ingest import nflverse
from wr_props.ingest.pipeline import run_ingest
from wr_props.ingest.transform import build_games

G1, G2, FUTURE = "2024_01_AAA_BBB", "2024_10_AAA_BBB", "2024_18_AAA_BBB"


def schedule_row(game_id: str, day: str, score: int | None) -> dict[str, Any]:
    return {
        "game_id": game_id,
        "season": 2024,
        "week": int(game_id[5:7]),
        "game_type": "REG",
        "gameday": day,
        "gametime": "13:00",
        "home_team": "BBB",
        "away_team": "AAA",
        "home_score": score,
        "away_score": score,
        "location": "Home",
        "home_rest": 7,
        "away_rest": 7,
        "spread_line": 3.5,
        "total_line": 44.5,
    }


def stats_row(game_id: str, player_id: str, targets: int, receptions: int) -> dict[str, Any]:
    return {
        "season": 2024,
        "week": int(game_id[5:7]),
        "game_id": game_id,
        "player_id": player_id,
        "team": "AAA",
        "opponent_team": "BBB",
        "attempts": 0,
        "sacks_suffered": 0,
        "passing_air_yards": 0,
        "carries": 0,
        "targets": targets,
        "receptions": receptions,
        "receiving_yards": receptions * 10,
        "receiving_air_yards": targets * 8,
        "receiving_tds": 0,
        "target_share": 0.2,
        "air_yards_share": 0.3,
    }


def snap_row(game_id: str, pfr_id: str, snaps: int) -> dict[str, Any]:
    return {
        "season": 2024,
        "week": int(game_id[5:7]),
        "game_id": game_id,
        "pfr_player_id": pfr_id,
        "team": "AAA",
        "opponent": "BBB",
        "offense_snaps": float(snaps),  # nflverse publishes these as floats
        "offense_pct": snaps / 60,
    }


def player_row(player_id: str, position: str) -> dict[str, Any]:
    return {
        "gsis_id": player_id,
        "pfr_id": f"pfr-{player_id}",
        "display_name": f"Player {player_id}",
        "position": position,
        "latest_team": "AAA",
        "status": "ACT",
        "rookie_season": 2020,
        "last_season": 2024,
    }


def roster_row(player_id: str | None, status: str) -> dict[str, Any]:
    return {
        "season": 2024,
        "week": 18,
        "team": "AAA",
        "gsis_id": player_id,
        "status": status,
    }


def injury_row(player_id: str, status: str) -> dict[str, Any]:
    return {
        "season": 2024,
        "week": 18,
        "team": "AAA",
        "gsis_id": player_id,
        "report_status": status,
        "practice_status": "Limited",
    }


class FakeNflverse:
    """Mutable stand-in for nflverse. Star has stats, blank and special do not or barely."""

    def __init__(self) -> None:
        self.data: dict[str, list[dict[str, Any]]] = {
            nflverse.SCHEDULES: [
                schedule_row(G1, "2024-09-08", 20),
                schedule_row(G2, "2024-11-10", 20),
                schedule_row(FUTURE, "2025-01-05", None),
            ],
            nflverse.PLAYERS: [
                player_row("star", "WR"),
                player_row("blank", "WR"),
                player_row("special", "WR"),
                player_row("end", "TE"),
            ],
            nflverse.PLAYER_STATS: [
                stats_row(G1, "star", 9, 6),
                stats_row(G1, "special", 0, 0),
                stats_row(G1, "end", 5, 4),
                stats_row(G2, "star", 7, 5),
            ],
            nflverse.SNAP_COUNTS: [
                snap_row(G1, "pfr-star", 55),
                snap_row(G1, "pfr-blank", 12),
                snap_row(G1, "pfr-special", 0),
                snap_row(G1, "pfr-end", 50),
                snap_row(G2, "pfr-star", 50),
            ],
            nflverse.WEEKLY_ROSTERS: [
                roster_row("star", "ACT"),
                roster_row("blank", "ACT"),
                roster_row("special", "RES"),
                roster_row("end", "ACT"),
                roster_row(None, "ACT"),
            ],
            nflverse.INJURIES: [injury_row("star", "Questionable")],
        }
        self.calls: list[tuple[str, int | None]] = []

    def __call__(self, dataset: str, season: int | None) -> pl.DataFrame:
        self.calls.append((dataset, season))
        return pl.DataFrame(self.data[dataset], infer_schema_length=None)

    def drop(self, dataset: str, game_id: str) -> None:
        self.data[dataset] = [r for r in self.data[dataset] if r["game_id"] != game_id]


@pytest.fixture
def source() -> FakeNflverse:
    return FakeNflverse()


def query(data_dir: Path, sql: str) -> list[tuple[Any, ...]]:
    with store.database(data_dir / store.DB_FILENAME).read() as con:
        return con.execute(sql).fetchall()


def player_games(data_dir: Path) -> set[tuple[Any, ...]]:
    return set(
        query(data_dir, "SELECT game_id, player_id, receptions, has_stat_row FROM player_games")
    )


def test_ingest_restores_zero_games_and_drops_non_receivers(
    source: FakeNflverse, tmp_path: Path
) -> None:
    run = run_ingest([2024], tmp_path, source)
    assert run.status == "success"
    assert run.warnings == []
    assert player_games(tmp_path) == {
        (G1, "star", 6, True),
        (G1, "blank", 0, False),
        (G2, "star", 5, True),
    }
    zero = query(
        tmp_path,
        "SELECT team, opponent, targets, target_share, offense_snaps FROM player_games "
        "WHERE player_id = 'blank'",
    )
    assert zero == [("AAA", "BBB", 0, 0.0, 12)]


def test_second_run_adds_nothing_and_reuses_snapshots(source: FakeNflverse, tmp_path: Path) -> None:
    run_ingest([2024], tmp_path, source)
    rows = player_games(tmp_path)
    files = set((tmp_path / "raw").rglob("*"))
    second = run_ingest([2024], tmp_path, source)
    assert {c.get("added", 0) for c in second.row_counts.values()} == {0}
    assert second.row_counts["weekly_rosters_2024"] == {"rows": 3}
    assert player_games(tmp_path) == rows
    assert set((tmp_path / "raw").rglob("*")) == files
    assert query(tmp_path, "SELECT count(*), count(DISTINCT run_timestamp) FROM runs") == [(2, 2)]


def test_stat_correction_updates_row_and_keeps_old_snapshot(
    source: FakeNflverse, tmp_path: Path
) -> None:
    run_ingest([2024], tmp_path, source)
    source.data[nflverse.PLAYER_STATS][0]["receptions"] = 7
    run_ingest([2024], tmp_path, source)
    assert (G1, "star", 7, True) in player_games(tmp_path)
    assert len(list((tmp_path / "raw" / "player_stats" / "2024").glob("*.parquet"))) == 2


def test_snaps_without_stats_never_become_zero_games(source: FakeNflverse, tmp_path: Path) -> None:
    source.drop(nflverse.PLAYER_STATS, G2)
    run = run_ingest([2024], tmp_path, source)
    assert {row[0] for row in player_games(tmp_path)} == {G1}
    assert len(run.warnings) == 1
    assert "player stats" in run.warnings[0]


def test_special_teams_row_is_removed_once_snaps_arrive(
    source: FakeNflverse, tmp_path: Path
) -> None:
    snaps = list(source.data[nflverse.SNAP_COUNTS])
    source.drop(nflverse.SNAP_COUNTS, G1)
    first = run_ingest([2024], tmp_path, source)
    assert (G1, "special", 0, True) in player_games(tmp_path)
    assert "snap counts" in first.warnings[0]
    source.data[nflverse.SNAP_COUNTS] = snaps
    second = run_ingest([2024], tmp_path, source)
    assert second.row_counts["player_games"]["removed"] == 1
    assert (G1, "special", 0, True) not in player_games(tmp_path)


def test_game_missing_from_a_later_download_keeps_its_rows(
    source: FakeNflverse, tmp_path: Path
) -> None:
    run_ingest([2024], tmp_path, source)
    before = player_games(tmp_path)
    source.drop(nflverse.PLAYER_STATS, G1)
    run_ingest([2024], tmp_path, source)
    assert player_games(tmp_path) == before


def test_failed_run_is_logged_and_changes_no_data(source: FakeNflverse, tmp_path: Path) -> None:
    run_ingest([2024], tmp_path, source)
    before = player_games(tmp_path)
    for row in source.data[nflverse.PLAYER_STATS]:
        del row["receptions"]
    with pytest.raises(nflverse.SchemaError, match="receptions"):
        run_ingest([2024], tmp_path, source)
    assert player_games(tmp_path) == before
    status, error, sources = query(
        tmp_path, "SELECT status, error, sources FROM runs ORDER BY run_timestamp DESC LIMIT 1"
    )[0]
    assert status == "failed"
    assert "receptions" in error
    assert "schedules" in json.loads(sources)


def test_error_during_save_rolls_back(
    source: FakeNflverse, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*_: object) -> int:
        raise RuntimeError("disk full")

    monkeypatch.setattr(store, "remove_stale_player_games", fail)
    with pytest.raises(RuntimeError):
        run_ingest([2024], tmp_path, source)
    assert query(tmp_path, "SELECT count(*) FROM games") == [(0,)]
    assert query(tmp_path, "SELECT status FROM runs") == [("failed",)]


def test_season_without_completed_games_skips_stats(source: FakeNflverse, tmp_path: Path) -> None:
    source.data[nflverse.SCHEDULES] = [schedule_row(FUTURE, "2025-01-05", None)]
    run_ingest([2024], tmp_path, source)
    assert not {call[0] for call in source.calls} & {nflverse.PLAYER_STATS, nflverse.SNAP_COUNTS}
    assert query(tmp_path, "SELECT game_id FROM games") == [(FUTURE,)]


def test_failed_optional_source_is_recorded_and_the_rest_is_saved(
    source: FakeNflverse, tmp_path: Path
) -> None:
    run_ingest([2024], tmp_path, source)
    del source.data[nflverse.WEEKLY_ROSTERS]
    source.data[nflverse.PLAYER_STATS][0]["receptions"] = 7
    run = run_ingest([2024], tmp_path, source)
    assert run.status == "partial"
    assert run.sources["weekly_rosters_2024"].startswith("failed: KeyError")
    assert "weekly_rosters" in run.warnings[0]
    assert (G1, "star", 7, True) in player_games(tmp_path)
    # The last good roster is still there.
    assert query(tmp_path, "SELECT count(*) FROM weekly_rosters") == [(3,)]


def test_withdrawn_injury_status_is_removed(source: FakeNflverse, tmp_path: Path) -> None:
    run_ingest([2024], tmp_path, source)
    source.data[nflverse.INJURIES] = [injury_row("blank", "Out")]
    run_ingest([2024], tmp_path, source)
    assert query(tmp_path, "SELECT player_id, report_status FROM injuries") == [("blank", "Out")]


def test_finished_season_needs_no_rosters(source: FakeNflverse, tmp_path: Path) -> None:
    source.data[nflverse.SCHEDULES].pop()
    assert run_ingest([2024], tmp_path, source).status == "success"
    assert not {call[0] for call in source.calls} & {nflverse.WEEKLY_ROSTERS, nflverse.INJURIES}


def test_unknown_season_fails(source: FakeNflverse, tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="2031"):
        run_ingest([2024, 2031], tmp_path, source)


def test_kickoff_is_utc_across_daylight_saving(source: FakeNflverse) -> None:
    schedules = nflverse.check_schema(nflverse.SCHEDULES, source(nflverse.SCHEDULES, None))
    kickoffs = build_games(schedules)["kickoff_utc"].to_list()
    assert kickoffs[:2] == [datetime(2024, 9, 8, 17), datetime(2024, 11, 10, 18)]


def test_check_schema_rejects_bad_keys(source: FakeNflverse) -> None:
    stats = source(nflverse.PLAYER_STATS, 2024)
    with pytest.raises(nflverse.SchemaError, match="duplicate"):
        nflverse.check_schema(nflverse.PLAYER_STATS, pl.concat([stats, stats]))
    with pytest.raises(nflverse.SchemaError, match="null"):
        nflverse.check_schema(
            nflverse.PLAYER_STATS, stats.with_columns(player_id=pl.lit(None, dtype=pl.String))
        )


def test_lines_are_keyed_by_source(tmp_path: Path) -> None:
    insert = "INSERT INTO reception_lines VALUES (2024, 1, 'g', 'p', 4.5, ?, now()::TIMESTAMP)"
    with store.database(tmp_path / store.DB_FILENAME).write() as con:
        con.execute(insert, ["manual"])
        con.execute(insert, ["csv"])
        with pytest.raises(duckdb.ConstraintException):
            con.execute(insert, ["csv"])


def test_connect_retries_when_locked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real, calls = duckdb.connect, []

    def flaky(*args: Any, **kwargs: Any) -> duckdb.DuckDBPyConnection:
        calls.append(args)
        if len(calls) == 1:
            raise duckdb.IOException("locked")
        return real(*args, **kwargs)

    monkeypatch.setattr(duckdb, "connect", flaky)
    db = store.database(tmp_path / store.DB_FILENAME)
    db.open(delay=0)
    with db.read() as con:
        assert store.count_rows(con, "games") == 0
    db.close()
    assert len(calls) == 2


def test_moved_team_gets_one_code_in_every_table(source: FakeNflverse, tmp_path: Path) -> None:
    for dataset, code in ((nflverse.SCHEDULES, "OAK"), (nflverse.SNAP_COUNTS, "OAK")):
        for row in source.data[dataset]:
            row.update({k: code for k, v in row.items() if v == "AAA"})
    for row in source.data[nflverse.PLAYER_STATS]:
        row["team"] = "LV"
    run_ingest([2024], tmp_path, source)
    assert query(tmp_path, "SELECT DISTINCT team FROM player_games") == [("LV",)]
    assert query(tmp_path, "SELECT DISTINCT away_team FROM games") == [("LV",)]


def test_player_row_that_contradicts_the_schedule_fails(
    source: FakeNflverse, tmp_path: Path
) -> None:
    source.data[nflverse.PLAYER_STATS][0]["opponent_team"] = "ZZZ"
    with pytest.raises(nflverse.SchemaError, match="do not match the schedule"):
        run_ingest([2024], tmp_path, source)


def test_team_totals_count_every_position(source: FakeNflverse, tmp_path: Path) -> None:
    passer = stats_row(G1, "passer", 0, 0) | {
        "attempts": 30,
        "sacks_suffered": 2,
        "passing_air_yards": 210,
        "carries": 3,
    }
    source.data[nflverse.PLAYER_STATS].append(passer)
    run_ingest([2024], tmp_path, source)
    totals = query(
        tmp_path,
        "SELECT team, opponent, pass_attempts, sacks, carries, targets, air_yards "
        f"FROM team_games WHERE game_id = '{G1}'",
    )
    assert totals == [("AAA", "BBB", 30, 2, 3, 14, 210)]
