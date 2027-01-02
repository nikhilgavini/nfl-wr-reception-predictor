"""The scheduled job: fetch, rebuild features, score and grade, then log how it went."""

from collections.abc import Callable
from datetime import datetime
from pathlib import Path

import duckdb

from wr_props.db import store
from wr_props.db.backup import back_up_daily
from wr_props.features.pipeline import run_features
from wr_props.ingest import nflverse
from wr_props.ingest.pipeline import run_ingest
from wr_props.ingest.transform import build_games
from wr_props.models.scoring import run_score
from wr_props.scheduler.season import in_off_season, nfl_season, season_under_way


def skip_reason(db_path: Path, now: datetime, fetch: nflverse.Fetch) -> str | None:
    """Return why a run at ``now`` has nothing to do, or None if it should go ahead."""
    if in_off_season(now):
        return "it is the off-season"
    with store.database(db_path).read() as con:
        if season_under_way(con.sql("SELECT season, kickoff_utc FROM games").pl(), now):
            return None
    # The saved schedule may predate a new season or playoff round, so look at a fresh one.
    schedules = nflverse.check_schema(nflverse.SCHEDULES, fetch(nflverse.SCHEDULES, None))
    return None if season_under_way(build_games(schedules), now) else "no season is under way"


def run_scheduled(
    data_dir: Path,
    model_dir: Path,
    *,
    force: bool = False,
    now: datetime | None = None,
    fetch: nflverse.Fetch = nflverse.fetch,
) -> store.RunRecord:
    """Refresh the current season, score upcoming games and grade finished ones.

    A failed download does not stop scoring from saved data, but the run is then ``partial``.
    It is ``failed`` if nothing could be scored, and ``skipped`` if there was nothing to do.
    Each step also logs its own row in ``runs``. The first run of a day that scores anything
    also backs up the database. ``now`` is for tests and replays.
    """
    db_path = data_dir / store.DB_FILENAME
    if not db_path.exists():
        # One season alone would give every WR a history that is too short.
        raise FileNotFoundError(
            f"no database at {db_path}; run `wr-props ingest --seasons 2016-2026` first"
        )
    started = now or store.utc_now()
    season = nfl_season(started)
    run = store.RunRecord("run", started, [season])
    with store.log_failure(db_path, run):
        reason = None if force else skip_reason(db_path, started, fetch)
        if reason:
            run.status = "skipped"
            run.warnings.append(f"nothing done: {reason}; use --force to run anyway")
        else:
            _run_steps(run, data_dir, model_dir, season, now, fetch)
            if run.status != "failed":
                try:
                    back_up_daily(data_dir, started)
                except (duckdb.Error, OSError) as exc:
                    run.warnings.append(f"no backup was made today: {exc}")
        with store.database(db_path).write() as con:
            store.record_run(con, run, store.utc_now())
    return run


def _run_steps(
    run: store.RunRecord,
    data_dir: Path,
    model_dir: Path,
    season: int,
    now: datetime | None,
    fetch: nflverse.Fetch,
) -> None:
    errors: list[str] = []

    def step(name: str, job: Callable[[], store.RunRecord]) -> bool:
        """Run one step and merge its results into ``run``. Returns whether it finished."""
        try:
            result = job()
        except Exception as exc:
            errors.append(f"{name}: {type(exc).__name__}: {exc}")
            run.sources[name] = "failed"
            return False
        run.sources |= result.sources | {name: result.status}
        run.row_counts |= result.row_counts
        run.warnings += result.warnings
        return True

    step("ingest", lambda: run_ingest([season], data_dir, fetch))
    # Without fresh features a score could mix old averages with new games, so stop there.
    scored = step("features", lambda: run_features(data_dir)) and step(
        "score", lambda: run_score(data_dir, model_dir, now)
    )
    run.error = "; ".join(errors) or None
    if not scored:
        run.status = "failed"
    elif errors or run.sources["ingest"] == "partial":
        run.status = "partial"
    else:
        run.status = "success"
