"""Build features for every past and upcoming WR game and save them."""

from pathlib import Path

import polars as pl

from wr_props.db import store
from wr_props.features.builder import build_features, played_targets, upcoming_targets


def run_features(data_dir: Path) -> store.RunRecord:
    """Rebuild the ``features`` table and log the run. Failures are logged, then raised."""
    db_path = data_dir / store.DB_FILENAME
    if not db_path.exists():
        raise FileNotFoundError(f"no database at {db_path}; run `wr-props ingest` first")
    run = store.RunRecord("features", store.utc_now(), [])
    db = store.database(db_path)
    with store.log_failure(db_path, run):
        with db.read() as con:
            games, players, player_games, team_games, rosters = (
                con.sql(f"SELECT * FROM {table}").pl()
                for table in ("games", "players", "player_games", "team_games", "weekly_rosters")
            )
        if player_games.is_empty():
            raise ValueError("no player games; run `wr-props ingest` first")
        run.seasons = sorted(set(games["season"]))
        played = played_targets(player_games)
        # A WR can already have stats for a game whose final score is not in yet.
        upcoming = upcoming_targets(games, players, rosters).join(
            played, on=["game_id", "player_id"], how="anti"
        )
        rows = build_features(pl.concat([played, upcoming]), games, player_games, team_games)
        run.sources = {"features": "games, players, player_games, team_games, weekly_rosters"}
        with db.write() as con, store.transaction(con):
            counts = store.replace_features(
                con, rows.with_columns(run_timestamp=pl.lit(run.run_timestamp))
            )
            run.row_counts["features"] = counts | {"upcoming": upcoming.height}
            run.status = "success"
            store.record_run(con, run, store.utc_now())
    return run
