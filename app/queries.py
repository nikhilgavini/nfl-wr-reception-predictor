"""Everything the dashboard reads and computes, without any Streamlit code."""

import math
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import duckdb
import polars as pl

from wr_props.db import store
from wr_props.models.artifact import TrainedModel
from wr_props.models.backtest import HIGH, score
from wr_props.models.estimators import baseline_over
from wr_props.models.grid import add_recent_receptions
from wr_props.models.scoring import ACTIVE_LINES, UPCOMING, predict_rows, price
from wr_props.scheduler.season import EASTERN, in_off_season, season_under_way

# DuckDB refuses read-only and writing connections to one file within a process, and every
# browser tab is a thread of the same process, so they take turns.
DB_LOCK = threading.RLock()

LEAN = 0.53
STALE_AFTER = timedelta(hours=24)
ROUNDS = {"WC": "Wild Card", "DIV": "Divisional", "CON": "Conference", "SB": "Super Bowl"}

# A WR can have a prediction but no features (scratched) or features but no prediction (past).
BOARD = f"""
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

TRACK_RECORD = """
SELECT o.week, g.kickoff_utc, pl.name, p.team, p.opponent, o.line, p.book_or_source,
    o.p_over, o.pick, o.receptions, o.result, o.hit
FROM graded_outcomes o
JOIN predictions p USING (season, week, game_id, player_id)
JOIN (SELECT game_id, kickoff_utc FROM games) g USING (game_id)
JOIN players pl USING (player_id)
WHERE o.season = ?
ORDER BY g.kickoff_utc DESC, pl.name
"""


@dataclass(frozen=True)
class Estimate:
    """P(over) at one line. ``p_over`` leaves out a push, whose chance is ``p_push``."""

    line: float
    p_over: float
    p_push: float
    baseline_p_over: float

    @property
    def pick(self) -> str:
        return "OVER" if self.p_over > 0.5 else "UNDER"

    @property
    def p_pick(self) -> float:
        return self.p_over if self.pick == "OVER" else 1 - self.p_over

    @property
    def edge(self) -> float:
        """How much likelier the pick is than the WR's own recent hit rate suggests."""
        change = self.p_over - self.baseline_p_over
        return change if self.pick == "OVER" else -change

    @property
    def tier(self) -> str:
        """``Confident`` is the bucket the backtest and the track record report on."""
        if self.p_pick >= HIGH:
            return "Confident"
        return "Lean" if self.p_pick >= LEAN else "Toss-up"


@contextmanager
def reading(data_dir: Path) -> Iterator[duckdb.DuckDBPyConnection]:
    """Open the database read-only for one short read."""
    with DB_LOCK, store.connect(data_dir / store.DB_FILENAME, read_only=True) as con:
        yield con


def _frame(con: duckdb.DuckDBPyConnection, sql: str, params: Any = None) -> pl.DataFrame:
    rows: pl.DataFrame = con.sql(sql, params=params).pl()
    return rows


def load_weeks(data_dir: Path) -> pl.DataFrame:
    """Return every week with WRs to show, with its round and last kickoff."""
    with reading(data_dir) as con:
        if not store.has_table(con, "features"):
            raise ValueError("no features; run `wr-props features` first")
        return _frame(
            con,
            "SELECT season, week, any_value(g.game_type) AS game_type, "
            "max(g.kickoff_utc) AS last_kickoff "
            "FROM features JOIN (SELECT game_id, game_type, kickoff_utc FROM games) g "
            "USING (game_id) GROUP BY season, week ORDER BY season, week",
        )


def default_week(weeks: pl.DataFrame, now: datetime) -> tuple[int, int]:
    """Return the first week with a game still to start, or else the latest one."""
    upcoming = weeks.filter(pl.col("last_kickoff") > now)
    row = (upcoming.head(1) if upcoming.height else weeks.tail(1)).row(0, named=True)
    return row["season"], row["week"]


def load_board(data_dir: Path, season: int, week: int, now: datetime) -> pl.DataFrame:
    """Return one row per WR of the week: matchup, lines, prediction, statuses and result."""
    with reading(data_dir) as con:
        return _frame(con, BOARD, {"season": season, "week": week, "now": now})


def load_game_log(data_dir: Path, player_id: str, before: datetime) -> pl.DataFrame:
    """Return the WR's games that kicked off before ``before``, oldest first."""
    with reading(data_dir) as con:
        return _frame(con, GAME_LOG, [player_id, before])


def load_features(data_dir: Path, game_id: str, player_id: str) -> dict[str, Any]:
    """Return the WR's pre-game features, or an empty dict if there are none."""
    with reading(data_dir) as con:
        rows = _frame(
            con, "SELECT * FROM features WHERE game_id = ? AND player_id = ?", [game_id, player_id]
        )
    return rows.row(0, named=True) if rows.height else {}


def load_open_row(data_dir: Path, game_id: str, player_id: str, now: datetime) -> pl.DataFrame:
    """Return the row that prices this WR, exactly as scoring builds it. Empty after kickoff."""
    with reading(data_dir) as con:
        rows = _frame(con, UPCOMING, [now, now])
        history = _frame(con, "SELECT * FROM player_games WHERE player_id = ?", [player_id])
        games = _frame(con, "SELECT * FROM games")
    rows = rows.filter(pl.col("game_id") == game_id, pl.col("player_id") == player_id)
    return add_recent_receptions(rows, history, games)


def worst_odds(probability: float) -> str:
    """Return the worst American odds whose implied probability is at most ``probability``.

    Rounds toward the bettor, so a bet at these odds never needs more than ``probability``.
    """
    if not 0 < probability < 1:
        return "n/a"
    against = 1 - probability
    exact = -100 * probability / against if probability > 0.5 else 100 * against / probability
    # Rounding first keeps float noise from moving a whole number such as -150 to -149.
    odds = math.ceil(round(exact, 6))
    return "+100" if odds == -100 else f"{odds:+d}"


def estimate(model: TrainedModel | None, row: pl.DataFrame, line: float) -> Estimate:
    """Price ``line`` without saving it. Without a model, the baseline stands in for it."""
    rows = row.with_columns(line=pl.lit(line))
    if model is None:
        p, push = price(lambda r: baseline_over("hit_rate", r), rows)
        return Estimate(line, float(p[0]), float(push[0]), float(p[0]))
    result = predict_rows(model, rows).row(0, named=True)
    return Estimate(line, result["p_over"], result["p_push"], result["baseline_p_over"])


def saved_estimate(wr: dict[str, Any]) -> Estimate | None:
    """Return the prediction saved for a board row, or None if it is missing or unpriced."""
    if wr["status"] != "priced":
        return None
    return Estimate(wr["predicted_line"], wr["p_over"], wr["p_push"], wr["baseline_p_over"])


def with_results(log: pl.DataFrame, line: float) -> pl.DataFrame:
    """Add ``result`` (over, under or push) of each game against ``line``."""
    catches = pl.col("receptions")
    return log.with_columns(
        result=pl.when(catches > line)
        .then(pl.lit("over"))
        .when(catches < line)
        .then(pl.lit("under"))
        .otherwise(pl.lit("push"))
    )


def load_track_record(data_dir: Path, season: int) -> pl.DataFrame:
    """Return the season's graded predictions, newest first."""
    with reading(data_dir) as con:
        return _frame(con, TRACK_RECORD, [season])


def summarize(graded: pl.DataFrame) -> dict[str, Any]:
    """Return the hit rate and SPEC metrics. Pushes and voids are only counted."""
    decided = graded.filter(pl.col("result").is_in(["over", "under"]))
    counts = {name: graded.filter(pl.col("result") == name).height for name in ("push", "void")}
    if decided.is_empty():
        return {"games": 0} | counts
    y = (decided["result"] == "over").cast(pl.Int8).to_numpy()
    hits = int(decided["hit"].sum())
    return score(y, decided["p_over"].to_numpy()) | {"hit_rate": hits / decided.height} | counts


@dataclass(frozen=True)
class SyncStatus:
    """What the top bar shows about data freshness."""

    label: str
    level: str  # good, warning, bad or idle
    detail: str
    last_sync: datetime | None
    last_scored: datetime | None
    messages: list[str]


def load_sync_status(data_dir: Path, now: datetime) -> SyncStatus:
    """Judge freshness from the run log. It cannot tell whether a schedule is set up."""
    with reading(data_dir) as con:
        good = "status IN ('success', 'partial')"
        synced, scored = (
            con.execute(
                f"SELECT max(finished_at) FROM runs WHERE kind = '{kind}' AND {good}"
            ).fetchall()[0][0]
            for kind in ("ingest", "score")
        )
        runs = con.execute(
            "SELECT status, error, CAST(warnings AS VARCHAR[]) FROM runs WHERE kind = 'run' "
            "ORDER BY run_timestamp DESC LIMIT 1"
        ).fetchall()
        in_season = not in_off_season(now) and season_under_way(
            _frame(con, "SELECT season, kickoff_utc FROM games"), now
        )
    status, error, warnings = runs[0] if runs else (None, None, [])
    messages = [m for m in (error, *(warnings or [])) if m]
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
    return SyncStatus(*judged, synced, scored, messages)


def eastern(moment: datetime) -> str:
    """Format naive UTC as US Eastern, such as ``Sun, Jan 3, 1:00 PM ET``."""
    local = moment.replace(tzinfo=UTC).astimezone(EASTERN)
    clock = f"{local:%I:%M %p}".lstrip("0")
    return f"{local:%a, %b} {local.day}, {clock} ET"


def matchup(game: dict[str, Any]) -> str:
    """Return the opponent as ``vs DET``, or ``@ DET`` for a road game."""
    return f"{'vs' if game['at_home'] or game['neutral_site'] else '@'} {game['opponent']}"


def week_name(week: int, game_type: str) -> str:
    """Return ``Week 7``, or the round's name in the playoffs."""
    return ROUNDS.get(game_type, f"Week {week}")
