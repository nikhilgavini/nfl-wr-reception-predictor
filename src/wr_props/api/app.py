"""Builds the web app and ties its parts to one database."""

import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

import duckdb
from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from wr_props.api.routes import router
from wr_props.api.security import Guard, SignIn
from wr_props.api.updates import Updater
from wr_props.api.web import add_pages
from wr_props.db import store
from wr_props.scheduler.runner import run_scheduled
from wr_props.services.weeks import load_weeks
from wr_props.settings import PASSWORD_HASH_VARIABLE, Settings

logger = logging.getLogger(__name__)


def create_app(
    settings: Settings,
    *,
    schedule: bool = True,
    update: Callable[[bool], store.RunRecord] | None = None,
) -> FastAPI:
    """Return the app for ``settings``, or raise ``ValueError`` or ``OSError`` if it cannot work.

    ``schedule`` turns scheduled updates on. ``update`` replaces the real update in tests.
    While the app runs, no other process can open the database.
    """
    if not settings.password_hash:
        raise ValueError(f"{PASSWORD_HASH_VARIABLE} is not set; run `wr-props set-password`")
    sign_in = SignIn(settings.password_hash)
    db = store.database(settings.data_dir / store.DB_FILENAME)
    if not load_weeks(settings.data_dir):
        raise ValueError("the database has no games to show; run `wr-props ingest` first")

    def run_update(force: bool) -> store.RunRecord:
        return run_scheduled(settings.data_dir, settings.model_dir, force=force)

    updater = Updater(update or run_update, settings.data_dir)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        db.open()
        try:
            if schedule:
                updater.follow_schedule()
            yield
        finally:
            updater.stop()
            db.close()

    # The interactive docs are off: they would describe the API to anyone on the network.
    app = FastAPI(title="WR Reception O/U", lifespan=lifespan, openapi_url=None)
    app.state.settings = settings
    app.state.sign_in = sign_in
    app.state.updater = updater
    app.add_middleware(Guard, sign_in=sign_in)
    app.add_exception_handler(RequestValidationError, _invalid_request)
    app.include_router(router)

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        """Say whether the database answers. Docker asks this, without signing in."""
        try:
            with db.read() as con:
                con.execute("SELECT 1").fetchall()
        except (duckdb.Error, OSError):
            raise HTTPException(503, "The database does not answer.") from None
        return {"status": "ok"}

    if settings.web_dir and (settings.web_dir / "index.html").is_file():
        add_pages(app, settings.web_dir)
    else:
        logger.warning("no built pages in %s, so only the API is served", settings.web_dir)
    return app


async def _invalid_request(_: Request, exc: Exception) -> JSONResponse:
    """Describe invalid input in one sentence, like every other error.

    The standard answer repeats the input, which could be a password.
    """
    assert isinstance(exc, RequestValidationError)
    problems = [f"{error['loc'][-1]}: {error['msg']}" for error in exc.errors()]
    return JSONResponse({"detail": "; ".join(problems)}, 422)
