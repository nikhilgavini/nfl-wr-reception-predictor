"""The weeks that have WRs to show."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from wr_props.db import store

WEEKS = """
SELECT season, week, any_value(g.game_type) AS game_type, max(g.kickoff_utc) AS last_kickoff
FROM features JOIN (SELECT game_id, game_type, kickoff_utc FROM games) g USING (game_id)
GROUP BY season, week ORDER BY season, week
"""


@dataclass(frozen=True)
class Week:
    """One week of a season. ``game_type`` names the playoff round."""

    season: int
    week: int
    game_type: str
    last_kickoff: datetime


def load_weeks(data_dir: Path) -> list[Week]:
    """Return every week with WRs to show, oldest first."""
    with store.database(data_dir / store.DB_FILENAME).read() as con:
        if not store.has_table(con, "features"):
            raise ValueError("no features; run `wr-props features` first")
        return [Week(*row) for row in con.execute(WEEKS).fetchall()]


def default_week(weeks: Sequence[Week], now: datetime) -> Week:
    """Return the first week with a game still to start, or else the latest one."""
    return next((w for w in weeks if w.last_kickoff > now), weeks[-1])
