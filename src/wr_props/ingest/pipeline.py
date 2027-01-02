"""Download, check, transform and save nflverse data."""

from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import polars as pl

from wr_props.db import store
from wr_props.ingest import nflverse
from wr_props.ingest.snapshots import save_snapshot
from wr_props.ingest.transform import (
    build_games,
    build_player_games,
    build_players,
    build_team_games,
    build_weekly_status,
    check_matchups,
)

SOURCE = "nflverse"
MAX_DOWNLOADS = 6
# Useful for upcoming games, but not worth failing a run over.
OPTIONAL = (nflverse.WEEKLY_ROSTERS, nflverse.INJURIES)


def run_ingest(
    seasons: Sequence[int], data_dir: Path, fetch: nflverse.Fetch = nflverse.fetch
) -> store.RunRecord:
    """Ingest ``seasons`` and log the run. Failures are logged, then raised.

    Data tables change in one transaction, so a failed run leaves them untouched. If only
    weekly rosters or injuries fail, the rest is saved and the run is marked ``partial``.
    """
    run = store.RunRecord("ingest", store.utc_now(), sorted(set(seasons)))
    db_path = data_dir / store.DB_FILENAME
    with store.log_failure(db_path, run):
        _ingest(run, db_path, data_dir / "raw", fetch)
    return run


def _ingest(run: store.RunRecord, db_path: Path, raw_dir: Path, fetch: nflverse.Fetch) -> None:
    def load(job: tuple[str, int | None]) -> pl.DataFrame:
        dataset, season = job
        data = fetch(dataset, season)
        path = save_snapshot(raw_dir, dataset, season, data, run.run_timestamp)
        name = dataset if season is None else f"{dataset}_{season}"
        run.sources[name] = path.relative_to(raw_dir).as_posix()
        return nflverse.check_schema(dataset, data)

    def load_optional(job: tuple[str, int]) -> pl.DataFrame | None:
        dataset, season = job
        try:
            return load(job)
        except Exception as exc:
            problem = f"{type(exc).__name__}: {exc}"
            run.sources[f"{dataset}_{season}"] = f"failed: {problem}"
            run.warnings.append(f"{dataset} {season} not updated: {problem}")
            return None

    with ThreadPoolExecutor(MAX_DOWNLOADS) as pool:
        schedules, players = pool.map(load, [(nflverse.SCHEDULES, None), (nflverse.PLAYERS, None)])
        games = build_games(schedules.filter(pl.col("season").is_in(run.seasons)))
        unknown = sorted(set(run.seasons) - set(games["season"]))
        if unknown:
            raise ValueError(f"no schedule for seasons {unknown}")
        completed = games.filter(pl.col("home_score").is_not_null())
        # Before a season's first game its stats files do not exist yet.
        played = sorted(set(completed["season"]))
        stats_jobs: list[tuple[str, int | None]] = [(nflverse.PLAYER_STATS, s) for s in played]
        snap_jobs: list[tuple[str, int | None]] = [(nflverse.SNAP_COUNTS, s) for s in played]
        frames = list(pool.map(load, stats_jobs + snap_jobs))
        # Only upcoming games need these, so finished seasons are skipped.
        open_seasons = sorted(set(games.filter(pl.col("home_score").is_null())["season"]))
        optional_jobs = [(dataset, season) for dataset in OPTIONAL for season in open_seasons]
        optional = list(zip(optional_jobs, pool.map(load_optional, optional_jobs), strict=True))

    wr_players = build_players(players)
    tables = {"games": games, "players": wr_players}
    covered: list[str] = []
    if played:
        stats = pl.concat(frames[: len(played)])
        snaps = pl.concat(frames[len(played) :])
        tables["player_games"] = build_player_games(wr_players, stats, snaps)
        tables["team_games"] = build_team_games(stats)
        check_matchups(tables["player_games"], games)
        check_matchups(tables["team_games"], games)
        with_stats, with_snaps = set(stats["game_id"]), set(snaps["game_id"])
        covered = sorted(with_stats & with_snaps)
        for label, present in (("player stats", with_stats), ("snap counts", with_snaps)):
            absent = sorted(set(completed["game_id"]) - present)
            if absent:
                run.warnings.append(f"{len(absent)} completed games lack {label}: {absent[:5]}")

    with store.database(db_path).write() as con, store.transaction(con):
        for table, rows in tables.items():
            stamped = rows.with_columns(
                source=pl.lit(SOURCE), run_timestamp=pl.lit(run.run_timestamp)
            )
            run.row_counts[table] = store.upsert(con, table, stamped)
        if played:
            run.row_counts["player_games"]["removed"] = store.remove_stale_player_games(
                con, tables["player_games"], covered
            )
        for (dataset, season), data in optional:
            if data is None:
                continue
            stamped = build_weekly_status(data, wr_players).with_columns(
                source=pl.lit(SOURCE), run_timestamp=pl.lit(run.run_timestamp)
            )
            run.row_counts[f"{dataset}_{season}"] = store.replace_season(
                con, dataset, season, stamped
            )
        failed = any(data is None for _, data in optional)
        run.status = "partial" if failed else "success"
        store.record_run(con, run, store.utc_now())
