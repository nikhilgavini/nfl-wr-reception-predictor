"""Graded predictions of a season and how good they were."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal

import numpy as np

from wr_props.models.backtest import score
from wr_props.services import read_frame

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
class GradedPick:
    """One graded prediction. ``hit`` is None for a push or void."""

    week: int
    kickoff_utc: datetime
    name: str
    team: str
    opponent: str
    line: float
    book_or_source: str
    p_over: float
    pick: str
    receptions: int | None
    result: Literal["over", "under", "push", "void"]
    hit: bool | None


@dataclass(frozen=True)
class Metrics:
    """How ``games`` decided picks did. Without any, every rate is None."""

    games: int
    pushes: int
    voids: int
    hit_rate: float | None = None
    under_rate: float | None = None
    brier: float | None = None
    log_loss: float | None = None
    confident: int = 0
    confident_hit_rate: float | None = None


def load_track_record(data_dir: Path, season: int) -> list[GradedPick]:
    """Return the season's graded predictions, newest first."""
    rows = read_frame(data_dir, TRACK_RECORD, [season])
    return [GradedPick(**row) for row in rows.iter_rows(named=True)]


def summarize(graded: Sequence[GradedPick]) -> Metrics:
    """Return the hit rate and SPEC metrics. Pushes and voids are only counted."""
    pushes, voids = (sum(g.result == name for g in graded) for name in ("push", "void"))
    decided = [g for g in graded if g.result in ("over", "under")]
    if not decided:
        return Metrics(0, pushes, voids)
    y = np.array([g.result == "over" for g in decided], dtype=np.int8)
    scores = score(y, np.array([g.p_over for g in decided]))
    return Metrics(
        games=len(decided),
        pushes=pushes,
        voids=voids,
        hit_rate=sum(bool(g.hit) for g in decided) / len(decided),
        under_rate=scores["under_rate"],
        brier=scores["brier"],
        log_loss=scores["log_loss"],
        confident=scores["confident"],
        confident_hit_rate=scores["confident_hit_rate"],
    )
