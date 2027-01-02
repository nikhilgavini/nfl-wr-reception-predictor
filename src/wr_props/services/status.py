"""How fresh the data and predictions are."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Literal

from wr_props.db import store
from wr_props.scheduler.season import in_off_season, season_under_way

STALE_AFTER = timedelta(hours=24)
Level = Literal["good", "warning", "bad", "idle"]


@dataclass(frozen=True)
class SyncStatus:
    """What the top bar shows about data freshness."""

    label: str
    level: Level
    detail: str
    last_sync: datetime | None
    last_scored: datetime | None
    messages: list[str]


def load_sync_status(data_dir: Path, now: datetime) -> SyncStatus:
    """Judge freshness from the run log. It cannot tell whether a schedule is set up."""
    with store.database(data_dir / store.DB_FILENAME).read() as con:
        synced, scored = (
            con.execute(
                "SELECT max(finished_at) FROM runs "
                "WHERE kind = ? AND status IN ('success', 'partial')",
                [kind],
            ).fetchall()[0][0]
            for kind in ("ingest", "score")
        )
        runs = con.execute(
            "SELECT status, error, CAST(warnings AS VARCHAR[]) FROM runs WHERE kind = 'run' "
            "ORDER BY run_timestamp DESC LIMIT 1"
        ).fetchall()
        in_season = not in_off_season(now) and season_under_way(
            con.sql("SELECT season, kickoff_utc FROM games").pl(), now
        )
    status, error, warnings = runs[0] if runs else (None, None, [])
    messages = [m for m in (error, *(warnings or [])) if m]
    judged: tuple[str, Level, str]
    if status == "failed":
        judged = ("Last update failed", "bad", "Nothing was scored. Older data is shown.")
    elif status == "partial":
        judged = ("Partly updated", "warning", "A source failed, so some data may be older.")
    elif not in_season:
        judged = ("Off-season", "idle", "Scheduled updates do nothing until the season starts.")
    elif synced is None or now - synced > STALE_AFTER:
        judged = ("Out of date", "warning", "No update in the last 24 hours. Is the schedule on?")
    else:
        judged = ("Up to date", "good", "The last update succeeded.")
    label, level, detail = judged
    return SyncStatus(label, level, detail, synced, scored, messages)
