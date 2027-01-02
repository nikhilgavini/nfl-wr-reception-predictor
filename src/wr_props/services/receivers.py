"""The WRs of a week, and one WR's past games and pre-game averages."""

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal

from wr_props.models.scoring import ACTIVE_LINES
from wr_props.services import read_frame

# A WR can have a prediction but no features (scratched) or features but no prediction (past).
RECEIVERS = f"""
WITH wrs AS (
    SELECT season, week, game_id, player_id, team, opponent FROM features
    WHERE season = $season AND week = $week
    UNION
    SELECT season, week, game_id, player_id, team, opponent FROM predictions
    WHERE season = $season AND week = $week
),
reports AS (
    SELECT season, week, max(run_timestamp) AS report_fetched_at FROM injuries GROUP BY ALL
)
SELECT w.*, pl.name, g.kickoff_utc, g.home_score IS NOT NULL AS final,
    g.home_team = w.team AS at_home, g.neutral_site,
    p.status, p.line AS predicted_line, p.book_or_source AS predicted_source,
    p.p_over, p.p_push, p.baseline_p_over, p.run_timestamp AS predicted_at,
    l.line AS active_line, l.book_or_source AS active_source,
    r.status AS roster_status, i.report_status, i.practice_status, reports.report_fetched_at,
    pg.receptions, o.result, o.hit
FROM wrs w
JOIN games g USING (game_id)
JOIN players pl USING (player_id)
LEFT JOIN predictions p USING (game_id, player_id)
LEFT JOIN ({ACTIVE_LINES.replace("?", "$now")}) l USING (game_id, player_id)
LEFT JOIN weekly_rosters r
    ON (r.season, r.week, r.team, r.player_id) = (w.season, w.week, w.team, w.player_id)
LEFT JOIN injuries i ON (i.season, i.week, i.player_id) = (w.season, w.week, w.player_id)
LEFT JOIN reports ON (reports.season, reports.week) = (w.season, w.week)
LEFT JOIN player_games pg ON (pg.game_id, pg.player_id) = (w.game_id, w.player_id)
LEFT JOIN graded_outcomes o ON (o.game_id, o.player_id) = (w.game_id, w.player_id)
ORDER BY pl.name, w.player_id
"""

# Only games before the selected one, so its own result never colors the view of it.
GAME_LOG = """
SELECT pg.season, pg.week, g.kickoff_utc, pg.team, pg.opponent,
    g.home_team = pg.team AS at_home, g.neutral_site, pg.targets, pg.receptions,
    pg.receiving_yards, pg.targets / nullif(t.targets, 0) AS target_share, pg.offense_pct
FROM player_games pg
JOIN games g USING (game_id)
LEFT JOIN team_games t ON (t.game_id, t.team) = (pg.game_id, pg.team)
WHERE pg.player_id = ? AND g.kickoff_utc < ?
ORDER BY g.kickoff_utc
"""

# The averages worth showing. Each has one value per window.
AVERAGES = (
    "receptions",
    "targets",
    "catch_rate",
    "target_share",
    "air_yards_share",
    "snap_share",
    "opp_wr_receptions",
    "opp_wr_targets",
    "opp_pass_attempts",
    "team_pass_attempts",
)
WINDOWS = ("l3", "l5", "l10", "season")


@dataclass(frozen=True)
class Receiver:
    """One WR in one game: matchup, lines, prediction, statuses and result.

    ``active_line`` is the line the next scoring would use; ``predicted_line`` is the one behind
    the saved prediction, which freezes at kickoff.
    """

    season: int
    week: int
    game_id: str
    player_id: str
    team: str
    opponent: str
    name: str
    kickoff_utc: datetime
    final: bool
    at_home: bool
    neutral_site: bool
    status: Literal["priced", "unpriced"] | None
    predicted_line: float | None
    predicted_source: str | None
    p_over: float | None
    p_push: float | None
    baseline_p_over: float | None
    predicted_at: datetime | None
    active_line: float | None
    active_source: str | None
    roster_status: str | None
    report_status: str | None
    practice_status: str | None
    report_fetched_at: datetime | None
    receptions: int | None
    result: Literal["over", "under", "push", "void"] | None
    hit: bool | None

    def is_open(self, now: datetime) -> bool:
        """Return whether the line can still change, which ends at kickoff."""
        return self.kickoff_utc > now and not self.final


@dataclass(frozen=True)
class PastGame:
    """One finished game of a WR. Shares run from 0 to 1."""

    season: int
    week: int
    kickoff_utc: datetime
    team: str
    opponent: str
    at_home: bool
    neutral_site: bool
    targets: int
    receptions: int
    receiving_yards: int
    target_share: float | None
    offense_pct: float | None

    def result(self, line: float) -> Literal["over", "under", "push"]:
        """Return how the game ended against ``line``."""
        if self.receptions == line:
            return "push"
        return "over" if self.receptions > line else "under"


@dataclass(frozen=True)
class PreGame:
    """What was known before a game. ``averages`` maps a name and a window to a value."""

    averages: dict[str, dict[str, float | None]]
    team_spread: float | None  # positive means the WR's team is favored
    total_line: float | None
    rest_days: int | None


def load_receivers(data_dir: Path, season: int, week: int, now: datetime) -> list[Receiver]:
    """Return the WRs of one week, by name."""
    rows = read_frame(data_dir, RECEIVERS, {"season": season, "week": week, "now": now})
    return [Receiver(**row) for row in rows.iter_rows(named=True)]


def find_receiver(data_dir: Path, game_id: str, player_id: str, now: datetime) -> Receiver | None:
    """Return one WR in one game, or None if there is no such pair."""
    weeks = read_frame(data_dir, "SELECT season, week FROM games WHERE game_id = ?", [game_id])
    for season, week in weeks.iter_rows():
        for wr in load_receivers(data_dir, season, week, now):
            if (wr.game_id, wr.player_id) == (game_id, player_id):
                return wr
    return None


def load_game_log(data_dir: Path, player_id: str, before: datetime) -> list[PastGame]:
    """Return the WR's games that kicked off before ``before``, oldest first."""
    rows = read_frame(data_dir, GAME_LOG, [player_id, before])
    return [PastGame(**row) for row in rows.iter_rows(named=True)]


def load_pre_game(data_dir: Path, game_id: str, player_id: str) -> PreGame | None:
    """Return the WR's pre-game averages and game context, or None if there are none."""
    rows = read_frame(
        data_dir,
        "SELECT * FROM features WHERE game_id = ? AND player_id = ?",
        [game_id, player_id],
    )
    if rows.is_empty():
        return None
    row = rows.row(0, named=True)
    return PreGame(
        # Not every average exists for every window.
        averages={name: {w: row.get(f"{name}_{w}") for w in WINDOWS} for name in AVERAGES},
        team_spread=row["team_spread"],
        total_line=row["total_line"],
        rest_days=row["rest_days"],
    )
