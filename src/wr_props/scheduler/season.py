"""Decide whether the NFL season is under way, so a scheduled run has something to do."""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import polars as pl

EASTERN = ZoneInfo("America/New_York")
# No games from March to July, so nothing needs to be downloaded to know that.
OFF_SEASON_MONTHS = (3, 4, 5, 6, 7)
LEAD = timedelta(days=7)  # score Week 1 before it starts
TAIL = timedelta(days=3)  # grade the last game and pick up stat corrections


def nfl_season(now: datetime) -> int:
    """Return the season naive UTC ``now`` belongs to. January and February are last year's."""
    local = now.replace(tzinfo=UTC).astimezone(EASTERN)
    return local.year if local.month >= 3 else local.year - 1


def in_off_season(now: datetime) -> bool:
    """Return whether ``now`` is in a month without any NFL games nearby."""
    return now.replace(tzinfo=UTC).astimezone(EASTERN).month in OFF_SEASON_MONTHS


def season_under_way(games: pl.DataFrame, now: datetime) -> bool:
    """Return whether ``now`` is between the season's first and last scheduled games.

    Weeks without games in between, such as the one before the Super Bowl, count too.
    """
    kickoffs = games.filter(pl.col("season") == nfl_season(now))["kickoff_utc"].to_list()
    return bool(kickoffs) and min(kickoffs) - LEAD <= now <= max(kickoffs) + TAIL
