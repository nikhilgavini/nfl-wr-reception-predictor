"""What the API accepts and returns. Frontend types are generated from these models."""

from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from wr_props.api.security import MAX_PASSWORD
from wr_props.ingest.lines import MAX_LINE, MIN_LINE
from wr_props.services import estimates
from wr_props.services.receivers import PastGame, Receiver
from wr_props.services.text import matchup

# The code uses naive UTC. Marking it as UTC makes it end in Z.
UtcTime = Annotated[datetime, AfterValidator(lambda moment: moment.replace(tzinfo=UTC))]
Line = Annotated[
    float,
    Field(
        ge=MIN_LINE, le=MAX_LINE, multiple_of=0.5, description="A whole or half number of catches"
    ),
]


class Model(BaseModel):
    """Base for every response. Can be filled from the services' dataclasses."""

    model_config = ConfigDict(from_attributes=True)


class Problem(Model):
    """Every error has this shape."""

    detail: str


class Password(Model):
    password: str = Field(max_length=MAX_PASSWORD)


class Session(Model):
    signed_in: bool


class Status(Model):
    """How fresh the data is, and what the last update had to say."""

    label: str
    level: Literal["good", "warning", "bad", "idle"]
    detail: str
    last_sync: UtcTime | None
    last_scored: UtcTime | None
    messages: list[str]


class WeekItem(Model):
    season: int
    week: int
    name: str


class Weeks(Model):
    weeks: list[WeekItem]
    default: WeekItem


class Estimate(Model):
    """Chances at one line. ``p_over`` assumes no push, whose chance is ``p_push``.

    Odds are break-even American odds, or null where none exist.
    """

    line: float
    p_over: float
    p_push: float
    baseline_p_over: float
    pick: Literal["OVER", "UNDER"]
    p_pick: float
    edge: float
    tier: Literal["Confident", "Lean", "Toss-up"]
    worst_odds: int | None
    worst_odds_over: int | None
    worst_odds_under: int | None

    @classmethod
    def of(cls, result: estimates.Estimate) -> "Estimate":
        return cls.model_validate(
            {
                name: getattr(result, name)
                for name in ("line", "p_over", "p_push", "baseline_p_over")
                + ("pick", "p_pick", "edge", "tier")
            }
            | {
                "worst_odds": estimates.worst_odds(result.p_pick),
                "worst_odds_over": estimates.worst_odds(result.p_over),
                "worst_odds_under": estimates.worst_odds(1 - result.p_over),
            }
        )


class ReceiverItem(Model):
    """One WR in one game.

    ``line`` is the active line until kickoff and then the one the prediction froze with. It is
    null if the WR is unpriced. ``status`` is null if no prediction was made.
    """

    season: int
    week: int
    game_id: str
    player_id: str
    name: str
    team: str
    opponent: str
    matchup: str
    kickoff_utc: UtcTime
    is_open: bool
    final: bool
    status: Literal["priced", "unpriced"] | None
    line: float | None
    line_source: str | None
    prediction: Estimate | None
    predicted_at: UtcTime | None
    roster_status: str | None
    report_status: str | None
    practice_status: str | None
    report_fetched_at: UtcTime | None
    receptions: int | None
    result: Literal["over", "under", "push", "void"] | None
    hit: bool | None

    @classmethod
    def of(cls, wr: Receiver, now: datetime) -> "ReceiverItem":
        is_open = wr.is_open(now)
        saved = estimates.saved_estimate(wr)
        return cls.model_validate(
            vars(wr)
            | {
                "matchup": matchup(wr),
                "is_open": is_open,
                "line": wr.active_line if is_open else wr.predicted_line,
                "line_source": wr.active_source if is_open else wr.predicted_source,
                "prediction": Estimate.of(saved) if saved else None,
            }
        )


class PastGameItem(Model):
    """One earlier game. Shares run from 0 to 1."""

    season: int
    week: int
    kickoff_utc: UtcTime
    team: str
    opponent: str
    matchup: str
    targets: int
    receptions: int
    receiving_yards: int
    target_share: float | None
    offense_pct: float | None

    @classmethod
    def of(cls, game: PastGame) -> "PastGameItem":
        return cls.model_validate(vars(game) | {"matchup": matchup(game)})


class PreGame(Model):
    """Averages before the game, by name and then by window (``l3``, ``l5``, ``l10``, ``season``).

    A positive ``team_spread`` means the WR's team is favored.
    """

    averages: dict[str, dict[str, float | None]]
    team_spread: float | None
    total_line: float | None
    rest_days: int | None


class EstimateAnswer(Model):
    """An estimate, or null, and a sentence on where it comes from or why there is none."""

    estimate: Estimate | None
    note: str


class ReceiverDetail(EstimateAnswer):
    """One WR's page. The estimate is for the receiver's own ``line``."""

    receiver: ReceiverItem
    game_log: list[PastGameItem]
    pre_game: PreGame | None


class NewLine(Model):
    line: Line


class UserMessage(Model):
    level: Literal["success", "info", "warning", "error"]
    text: str


class LineChange(Model):
    """``messages`` can hold an error even though the lines were saved, if scoring failed."""

    messages: list[UserMessage]


class Update(Model):
    id: str
    state: Literal["running", "success", "partial", "failed", "skipped"]
    started_at: UtcTime
    finished_at: UtcTime | None
    messages: list[str]


class GradedPick(Model):
    week: int
    kickoff_utc: UtcTime
    name: str
    team: str
    opponent: str
    line: float
    book_or_source: str
    p_over: float
    pick: Literal["OVER", "UNDER"]
    receptions: int | None
    result: Literal["over", "under", "push", "void"]
    hit: bool | None


class Metrics(Model):
    """Rates are null without any decided game. Pushes and voids are only counted."""

    games: int
    pushes: int
    voids: int
    hit_rate: float | None
    under_rate: float | None
    brier: float | None
    log_loss: float | None
    confident: int
    confident_hit_rate: float | None


class Backtest(Model):
    """The model on past seasons it was not chosen on, with generated lines."""

    games: int
    confident_hit_rate: float | None
    under_rate: float


class TrackRecord(Model):
    season: int
    metrics: Metrics
    graded: list[GradedPick]
    backtest: Backtest | None
    model_problem: str | None
