"""The estimate for a WR at a line: the saved one, or a what-if that saves nothing."""

import math
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from pathlib import Path

import polars as pl

from wr_props.db import store
from wr_props.models.artifact import (
    MODEL_FILE,
    ColumnMismatchError,
    TrainedModel,
    load_model,
    model_folder,
)
from wr_props.models.backtest import HIGH
from wr_props.models.estimators import baseline_over
from wr_props.models.grid import add_recent_receptions
from wr_props.models.scoring import UPCOMING, predict_rows, price
from wr_props.services.receivers import Receiver
from wr_props.services.text import eastern

LEAN = 0.53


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


def worst_odds(probability: float) -> int | None:
    """Return the worst American odds whose implied probability is at most ``probability``.

    Rounds toward the bettor, so a bet at these odds never needs more than ``probability``.
    Returns None if the probability is 0 or 1, which has no odds.
    """
    if not 0 < probability < 1:
        return None
    against = 1 - probability
    exact = -100 * probability / against if probability > 0.5 else 100 * against / probability
    # Rounding first keeps float noise from moving a whole number such as -150 to -149.
    odds = math.ceil(round(exact, 6))
    return 100 if odds == -100 else odds


@lru_cache(maxsize=1)
def _cached_model(model_dir: Path, folder: Path, version: int) -> TrainedModel:
    return load_model(model_dir)


def current_model(model_dir: Path) -> tuple[TrainedModel | None, str | None]:
    """Return the trained model, or None and the reason there is none."""
    try:
        folder = model_folder(model_dir)
        return _cached_model(model_dir, folder, (folder / MODEL_FILE).stat().st_mtime_ns), None
    except FileNotFoundError:
        return None, "there is no trained model; run `wr-props train`"
    except ColumnMismatchError as exc:
        return None, str(exc)


def load_open_row(data_dir: Path, game_id: str, player_id: str, now: datetime) -> pl.DataFrame:
    """Return the row that prices this WR, exactly as scoring builds it. Empty after kickoff."""
    with store.database(data_dir / store.DB_FILENAME).read() as con:
        rows = con.sql(UPCOMING, params=[now, now]).pl()
        history = con.sql("SELECT * FROM player_games WHERE player_id = ?", params=[player_id]).pl()
        games = con.sql("SELECT * FROM games").pl()
    rows = rows.filter(pl.col("game_id") == game_id, pl.col("player_id") == player_id)
    return add_recent_receptions(rows, history, games)


def estimate(model: TrainedModel | None, row: pl.DataFrame, line: float) -> Estimate:
    """Price ``line`` without saving it. Without a model, the baseline stands in for it."""
    rows = row.with_columns(line=pl.lit(line))
    if model is None:
        p, push = price(lambda r: baseline_over("hit_rate", r), rows)
        return Estimate(line, float(p[0]), float(push[0]), float(p[0]))
    result = predict_rows(model, rows).row(0, named=True)
    return Estimate(line, result["p_over"], result["p_push"], result["baseline_p_over"])


def saved_estimate(wr: Receiver) -> Estimate | None:
    """Return the prediction saved for ``wr``, or None if it is missing or unpriced."""
    if wr.status != "priced":
        return None
    # The database fills these together; the check is for the type checker.
    assert wr.predicted_line is not None and wr.p_over is not None
    assert wr.p_push is not None and wr.baseline_p_over is not None
    return Estimate(wr.predicted_line, wr.p_over, wr.p_push, wr.baseline_p_over)


def find_estimate(
    data_dir: Path, model_dir: Path, wr: Receiver, line: float | None, now: datetime
) -> tuple[Estimate | None, str]:
    """Return the estimate at ``line`` and a sentence on where it comes from or why not."""
    saved = saved_estimate(wr)
    is_open = wr.is_open(now)
    if line is None:
        if wr.status is None and not is_open:
            return None, "No prediction was made for this game."
        if not is_open:
            return None, "Unpriced: no line was saved before kickoff."
        return None, "Unpriced: enter a line to see an estimate."
    if saved and saved.line == line and (not is_open or wr.active_line == line):
        assert wr.predicted_at is not None
        when = f"Saved prediction from {eastern(wr.predicted_at)}."
        return saved, when if is_open else f"{when} Frozen at kickoff."
    if not is_open:
        if saved:
            return None, f"The prediction froze at kickoff with a line of {saved.line:g}."
        return None, "This game was not priced before kickoff, so there is no estimate."
    model, problem = current_model(model_dir)
    row = load_open_row(data_dir, wr.game_id, wr.player_id, now)
    if row.is_empty():
        return None, "This game can no longer be priced."
    note = "What-if estimate. It is not saved."
    if wr.active_line == line:
        note = "This line has not been scored yet. The next update will save the prediction."
    if problem:
        note += f" It shows the baseline hit rate, not a model, because {problem}."
    return estimate(model, row, line), note
