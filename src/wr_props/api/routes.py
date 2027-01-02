"""The routes under ``/api``. ``security.Guard`` has checked each request before it gets here."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from wr_props.api import schemas
from wr_props.api.security import COOKIE, SESSION_SECONDS, SignIn, TooManyAttemptsError
from wr_props.api.updates import Updater
from wr_props.db import store
from wr_props.services import actions, estimates, receivers, status, track_record, weeks
from wr_props.services.receivers import Receiver
from wr_props.services.text import week_name
from wr_props.settings import Settings

PROBLEMS: dict[int | str, dict[str, object]] = {
    code: {"model": schemas.Problem} for code in (401, 403, 422)
}
NOT_FOUND: dict[int | str, dict[str, object]] = {404: {"model": schemas.Problem}}
CONFLICT: dict[int | str, dict[str, object]] = {409: {"model": schemas.Problem}}

router = APIRouter(prefix="/api", responses=PROBLEMS)


def _settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def _sign_in(request: Request) -> SignIn:
    sign_in: SignIn = request.app.state.sign_in
    return sign_in


def _updater(request: Request) -> Updater:
    updater: Updater = request.app.state.updater
    return updater


AppSettings = Annotated[Settings, Depends(_settings)]
AppSignIn = Annotated[SignIn, Depends(_sign_in)]
AppUpdater = Annotated[Updater, Depends(_updater)]


def _receiver(game_id: str, player_id: str, settings: AppSettings) -> Receiver:
    wr = receivers.find_receiver(settings.data_dir, game_id, player_id, store.utc_now())
    if wr is None:
        raise HTTPException(404, "There is no such receiver in that game.")
    return wr


ChosenReceiver = Annotated[Receiver, Depends(_receiver)]


# Sign-in


@router.post("/login", responses={429: {"model": schemas.Problem}})
def login(
    body: schemas.Password, request: Request, response: Response, sign_in: AppSignIn
) -> schemas.Session:
    """Sign in with the household password."""
    client = request.client.host if request.client else ""
    try:
        correct = sign_in.check_password(body.password, client)
    except TooManyAttemptsError as exc:
        seconds = int(exc.seconds) + 1
        raise HTTPException(
            429,
            f"Too many wrong passwords. Try again in {seconds} s.",
            headers={"Retry-After": str(seconds)},
        ) from None
    if not correct:
        raise HTTPException(401, "Wrong password.")
    # Not Secure: the home network uses plain HTTP, where browsers would drop such a cookie.
    response.set_cookie(
        COOKIE, sign_in.new_session(), max_age=SESSION_SECONDS, httponly=True, samesite="lax"
    )
    return schemas.Session(signed_in=True)


@router.post("/logout")
def logout(response: Response) -> schemas.Session:
    """Sign this browser out."""
    response.delete_cookie(COOKIE, httponly=True, samesite="lax")
    return schemas.Session(signed_in=False)


@router.get("/session")
def session(request: Request, sign_in: AppSignIn) -> schemas.Session:
    """Say whether this browser is signed in."""
    return schemas.Session(signed_in=sign_in.is_signed_in(request))


# Reading


@router.get("/status")
def get_status(settings: AppSettings) -> schemas.Status:
    """Return how fresh the data is and the last update's messages."""
    sync = status.load_sync_status(settings.data_dir, store.utc_now())
    return schemas.Status.model_validate(sync)


@router.get("/weeks")
def get_weeks(settings: AppSettings) -> schemas.Weeks:
    """Return every week with WRs, oldest first, and the one to show first."""

    def item(week: weeks.Week) -> schemas.WeekItem:
        name = week_name(week.week, week.game_type)
        return schemas.WeekItem(season=week.season, week=week.week, name=name)

    found = weeks.load_weeks(settings.data_dir)
    return schemas.Weeks(
        weeks=[item(week) for week in found],
        default=item(weeks.default_week(found, store.utc_now())),
    )


@router.get("/weeks/{season}/{week}/receivers")
def get_receivers(season: int, week: int, settings: AppSettings) -> list[schemas.ReceiverItem]:
    """Return the week's WRs by name. The list is empty if there are none."""
    now = store.utc_now()
    found = receivers.load_receivers(settings.data_dir, season, week, now)
    return [schemas.ReceiverItem.of(wr, now) for wr in found]


@router.get("/games/{game_id}/receivers/{player_id}", responses=NOT_FOUND)
def get_receiver(wr: ChosenReceiver, settings: AppSettings) -> schemas.ReceiverDetail:
    """Return one WR's prediction, earlier games and pre-game averages."""
    now = store.utc_now()
    item = schemas.ReceiverItem.of(wr, now)
    answer = _estimate(settings, wr, item.line)
    log = receivers.load_game_log(settings.data_dir, wr.player_id, wr.kickoff_utc)
    pre_game = receivers.load_pre_game(settings.data_dir, wr.game_id, wr.player_id)
    return schemas.ReceiverDetail(
        receiver=item,
        estimate=answer.estimate,
        note=answer.note,
        game_log=[schemas.PastGameItem.of(game) for game in log],
        pre_game=schemas.PreGame.model_validate(pre_game) if pre_game else None,
    )


@router.get("/games/{game_id}/receivers/{player_id}/estimate", responses=NOT_FOUND)
def get_estimate(
    line: schemas.Line, wr: ChosenReceiver, settings: AppSettings
) -> schemas.EstimateAnswer:
    """Return the estimate at any line, without saving anything."""
    return _estimate(settings, wr, line)


def _estimate(settings: Settings, wr: Receiver, line: float | None) -> schemas.EstimateAnswer:
    result, note = estimates.find_estimate(
        settings.data_dir, settings.model_dir, wr, line, store.utc_now()
    )
    return schemas.EstimateAnswer(
        estimate=schemas.Estimate.of(result) if result else None, note=note
    )


@router.get("/track-record/{season}")
def get_track_record(season: int, settings: AppSettings) -> schemas.TrackRecord:
    """Return the season's graded predictions and how the model did on past seasons."""
    graded = track_record.load_track_record(settings.data_dir, season)
    model, problem = estimates.current_model(settings.model_dir)
    past = model.metadata["backtest"].get("clean") if model else None
    return schemas.TrackRecord(
        season=season,
        metrics=schemas.Metrics.model_validate(track_record.summarize(graded)),
        graded=[schemas.GradedPick.model_validate(pick) for pick in graded],
        backtest=schemas.Backtest.model_validate(past) if past else None,
        model_problem=problem,
    )


# Changing


@router.put("/games/{game_id}/receivers/{player_id}/line", responses=NOT_FOUND | CONFLICT)
def put_line(
    body: schemas.NewLine, wr: ChosenReceiver, settings: AppSettings
) -> schemas.LineChange:
    """Save a line entered by hand and score again. Refused after kickoff."""
    return _changed(actions.save_line(settings.data_dir, settings.model_dir, wr, body.line), 409)


@router.delete("/games/{game_id}/receivers/{player_id}/line", responses=NOT_FOUND | CONFLICT)
def delete_line(wr: ChosenReceiver, settings: AppSettings) -> schemas.LineChange:
    """Remove the line entered by hand and score again. Refused after kickoff."""
    return _changed(actions.remove_line(settings.data_dir, settings.model_dir, wr), 409)


async def _body(request: Request) -> bytes:
    return await request.body()


@router.post(
    "/lines/import",
    responses={413: {"model": schemas.Problem}},
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"text/csv": {"schema": {"type": "string", "format": "binary"}}},
        }
    },
)
def import_lines(
    content: Annotated[bytes, Depends(_body)], settings: AppSettings
) -> schemas.LineChange:
    """Import the CSV file sent as the request body. Each skipped row gets a message."""
    return _changed(actions.import_csv(settings.data_dir, settings.model_dir, content), 422)


def _changed(change: actions.LineChange, refused: int) -> schemas.LineChange:
    if not change.saved:
        raise HTTPException(refused, " ".join(message.text for message in change.messages))
    return schemas.LineChange.model_validate(change)


@router.post("/updates", status_code=202)
def post_update(updater: AppUpdater) -> schemas.Update:
    """Start an update, or return the one that is already running."""
    return schemas.Update.model_validate(updater.start(force=True))


@router.get("/updates/current")
def get_current_update(updater: AppUpdater) -> schemas.Update | None:
    """Return the running update, or else the last one since the app started."""
    update = updater.current
    return schemas.Update.model_validate(update) if update else None
