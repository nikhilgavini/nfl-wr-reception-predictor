"""Tests for the web API: sign-in, every route, lines, updates and the schedule."""

import threading
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from argon2 import PasswordHasher
from fastapi import FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from conftest import StubModel
from test_ingest import FUTURE, FakeNflverse, query
from test_scheduler import AFTER, BEFORE, HEADER, KICKOFF, finish, predictions, refresh
from wr_props.api import security
from wr_props.api.app import create_app
from wr_props.api.security import COOKIE, PUBLIC, SESSION_SECONDS, SignIn, TooManyAttemptsError
from wr_props.api.updates import Updater
from wr_props.db import store
from wr_props.scheduler.timetable import is_due, latest_slot
from wr_props.settings import Settings

PASSWORD = "correct horse"
# Weak on purpose, so the tests are fast.
HASH = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1).hash(PASSWORD)
ORIGIN = {"Origin": "http://testserver"}
STAR = f"/api/games/{FUTURE}/receivers/star"
BLANK = f"/api/games/{FUTURE}/receivers/blank"


class FullStubModel(StubModel):
    metadata = StubModel.metadata | {
        "backtest": {"clean": {"games": 10, "confident_hit_rate": 0.6, "under_rate": 0.5}}
    }


class Clock:
    """The time the app sees."""

    def __init__(self) -> None:
        self.now = BEFORE


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    clock = Clock()
    monkeypatch.setattr(store, "utc_now", lambda: clock.now)
    return clock


@pytest.fixture
def app(data: Path, clock: Clock, source: FakeNflverse, monkeypatch: pytest.MonkeyPatch) -> FastAPI:
    monkeypatch.setattr(
        "wr_props.services.estimates.current_model", lambda _: (FullStubModel(), None)
    )
    return create_app(
        Settings(data, data, HASH),
        schedule=False,
        update=lambda force: refresh(data, source, clock.now),
    )


@pytest.fixture
def visitor(app: FastAPI) -> Iterator[TestClient]:
    """A browser on the app's own pages that has not signed in."""
    with TestClient(app, headers=ORIGIN) as client:
        yield client


@pytest.fixture
def client(visitor: TestClient) -> TestClient:
    assert visitor.post("/api/login", json={"password": PASSWORD}).status_code == 200
    return visitor


def wait_for_update(client: TestClient) -> dict[str, Any]:
    client.app.state.updater._worker.join(10)  # type: ignore[attr-defined]
    update: dict[str, Any] = client.get("/api/updates/current").json()
    return update


# Sign-in


def api_routes(routes: list[Any]) -> list[tuple[str, str]]:
    """Return the method and path of every route, including those of included routers."""
    found = []
    for route in routes:
        if isinstance(route, APIRoute):
            found += [(method, route.path) for method in route.methods or ()]
        elif hasattr(route, "original_router"):
            found += api_routes(route.original_router.routes)
    return found


def test_every_route_needs_a_session(visitor: TestClient, app: FastAPI) -> None:
    routes = api_routes(app.routes)
    assert len(routes) == 15
    for method, path in routes:
        if path in PUBLIC or path == "/healthz":
            continue
        response = visitor.request(method, path)
        assert (response.status_code, response.json()) == (401, {"detail": "Sign in first."}), path
    assert visitor.get("/api/no-such-route").status_code == 401
    # The Host header must not be able to hide the path.
    assert visitor.get("/api/status", headers={"Host": "testserver/x?"}).status_code == 401
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert visitor.get(path).status_code == 404


def test_sign_in_and_out(visitor: TestClient) -> None:
    assert visitor.get("/api/session").json() == {"signed_in": False}
    wrong = visitor.post("/api/login", json={"password": "wrong"})
    assert (wrong.status_code, wrong.json()) == (401, {"detail": "Wrong password."})
    assert COOKIE not in visitor.cookies
    right = visitor.post("/api/login", json={"password": PASSWORD})
    cookie = right.headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=lax" in cookie
    assert f"Max-Age={SESSION_SECONDS}" in cookie
    assert visitor.get("/api/session").json() == {"signed_in": True}
    assert visitor.get("/api/status").status_code == 200
    assert visitor.post("/api/logout").json() == {"signed_in": False}
    assert visitor.get("/api/status").status_code == 401


def test_changes_must_come_from_the_apps_own_pages(client: TestClient) -> None:
    for origin in ("http://evil.example", "null", ""):
        response = client.put(f"{STAR}/line", json={"line": 3.5}, headers={"Origin": origin})
        assert response.status_code == 403
    del client.headers["Origin"]
    assert client.post("/api/updates").status_code == 403
    assert client.get("/api/status").status_code == 200


def cookie_works(sign_in: SignIn, value: str) -> bool:
    header = (b"cookie", f"{COOKIE}={value}".encode("latin-1"))
    return sign_in.is_signed_in(security.Request({"type": "http", "headers": [header]}))


def test_session_ends_by_time_tampering_or_a_new_password() -> None:
    now = [1000.0]
    sign_in = SignIn(HASH, clock=lambda: now[0])
    value = sign_in.new_session()
    assert cookie_works(sign_in, value)
    expires, signature = value.split(".")
    for bad in ("", ".", "é.é", expires, f"{int(expires) + 1}.{signature}"):
        assert not cookie_works(sign_in, bad)
    same_password_again = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1).hash(PASSWORD)
    assert not cookie_works(SignIn(same_password_again, clock=lambda: now[0]), value)
    now[0] += SESSION_SECONDS
    assert not cookie_works(sign_in, value)


def test_repeated_wrong_passwords_are_slowed_down() -> None:
    now = [1000.0]
    sign_in = SignIn(HASH, clock=lambda: now[0])
    waits = []
    for _ in range(security.FREE_ATTEMPTS + 8):
        try:
            assert not sign_in.check_password("wrong", "phone")
        except TooManyAttemptsError as exc:
            waits.append(exc.seconds)
            now[0] += exc.seconds
            assert not sign_in.check_password("wrong", "phone")
    assert waits == [1, 2, 4, 8, 16, 32, 60, 60]
    with pytest.raises(TooManyAttemptsError):
        sign_in.check_password(PASSWORD, "phone")  # even the right one has to wait
    assert sign_in.check_password(PASSWORD, "laptop")
    now[0] += security.MAX_WAIT
    assert sign_in.check_password(PASSWORD, "phone")
    assert not sign_in.check_password("wrong", "phone")  # the count starts again


def test_waiting_time_is_sent(visitor: TestClient) -> None:
    for _ in range(security.FREE_ATTEMPTS):
        assert visitor.post("/api/login", json={"password": "wrong"}).status_code == 401
    response = visitor.post("/api/login", json={"password": PASSWORD})
    assert response.status_code == 429
    assert int(response.headers["retry-after"]) >= 1


def test_invalid_input_is_not_repeated(visitor: TestClient) -> None:
    response = visitor.post("/api/login", json={"password": "s3cret" * 100})
    assert response.status_code == 422
    assert "s3cret" not in response.text
    assert response.json()["detail"].startswith("password: ")


# Reading


def test_health_needs_no_session(visitor: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    assert visitor.get("/healthz").json() == {"status": "ok"}

    def fail(_: object) -> None:
        raise OSError("gone")

    monkeypatch.setattr(store.Database, "read", fail)
    assert visitor.get("/healthz").status_code == 503


def test_status_and_weeks(client: TestClient) -> None:
    status = client.get("/api/status").json()
    assert status["last_scored"] is None
    assert status["last_sync"].endswith("Z")
    weeks = client.get("/api/weeks").json()
    assert weeks["default"] == {"season": 2024, "week": 18, "name": "Week 18"}
    assert [w["week"] for w in weeks["weeks"]] == [1, 10, 18]


def test_week_lists_every_wr(client: TestClient) -> None:
    client.put(f"{STAR}/line", json={"line": 3.5})
    blank, star = client.get("/api/weeks/2024/18/receivers").json()
    assert (blank["status"], blank["line"], blank["prediction"]) == ("unpriced", None, None)
    assert (star["matchup"], star["kickoff_utc"]) == ("@ BBB", "2025-01-05T18:00:00Z")
    assert (star["line"], star["line_source"], star["is_open"]) == (3.5, "manual", True)
    assert star["report_status"] == "Questionable"
    prediction = star["prediction"]
    assert prediction["p_over"] == pytest.approx(0.6)
    assert (prediction["pick"], prediction["tier"]) == ("OVER", "Confident")
    assert (prediction["worst_odds"], prediction["worst_odds_under"]) == (-150, 150)
    assert client.get("/api/weeks/2024/5/receivers").json() == []


def test_receiver_page(client: TestClient) -> None:
    page = client.get(STAR).json()
    assert page["receiver"]["name"] == "Player star"
    assert page["estimate"] is None
    assert page["note"].startswith("Unpriced")
    assert [g["receptions"] for g in page["game_log"]] == [6, 5]
    assert page["pre_game"]["averages"]["receptions"]["l3"] == 5.5
    client.put(f"{STAR}/line", json={"line": 3.5})
    page = client.get(STAR).json()
    assert page["estimate"]["line"] == 3.5
    assert page["note"].startswith("Saved prediction")


def test_unknown_receiver(client: TestClient) -> None:
    for path in (f"/api/games/{FUTURE}/receivers/nobody", "/api/games/none/receivers/star"):
        for method, tail, body in (
            ("GET", "", None),
            ("GET", "/estimate?line=3.5", None),
            ("PUT", "/line", {"line": 3.5}),
            ("DELETE", "/line", None),
        ):
            assert client.request(method, path + tail, json=body).status_code == 404


def test_what_if_saves_nothing(client: TestClient, data: Path) -> None:
    answer = client.get(f"{STAR}/estimate", params={"line": 5}).json()
    assert answer["estimate"]["p_push"] == pytest.approx(0.1)
    assert answer["note"].startswith("What-if")
    assert query(data, "SELECT count(*) FROM reception_lines") == [(0,)]


@pytest.mark.parametrize("line", ["4.3", "0", "11", "nan", "inf", "x"])
def test_bad_lines_are_refused(client: TestClient, line: str) -> None:
    response = client.get(f"{STAR}/estimate", params={"line": line})
    assert response.status_code == 422
    assert response.json()["detail"].startswith("line: ")
    content = f'{{"line": {line if line != "x" else "null"}}}'.replace("nan", "NaN")
    assert client.put(f"{STAR}/line", content=content).status_code == 422


def test_track_record(client: TestClient, clock: Clock, source: FakeNflverse) -> None:
    empty = client.get("/api/track-record/2024").json()
    assert (empty["graded"], empty["metrics"]["hit_rate"]) == ([], None)
    assert empty["backtest"]["games"] == 10
    client.put(f"{STAR}/line", json={"line": 3.5})
    client.put(f"{BLANK}/line", json={"line": 3.5})
    finish(source, 7)
    clock.now = AFTER
    client.post("/api/updates")
    assert wait_for_update(client)["state"] == "success"
    record = client.get("/api/track-record/2024").json()
    assert {g["name"]: g["result"] for g in record["graded"]} == {
        "Player star": "over",
        "Player blank": "void",
    }
    assert (record["metrics"]["games"], record["metrics"]["voids"]) == (1, 1)
    star = client.get(STAR).json()["receiver"]
    assert (star["is_open"], star["line"], star["receptions"], star["hit"]) == (False, 3.5, 7, True)


# Changing lines


def test_line_is_saved_scored_and_removed(client: TestClient, data: Path) -> None:
    response = client.put(f"{STAR}/line", json={"line": 3.5})
    assert response.json() == {
        "messages": [{"level": "success", "text": "Saved 3.5 for Player star."}]
    }
    assert predictions(data, "line")["star"] == (3.5,)
    assert client.delete(f"{STAR}/line").status_code == 200
    assert predictions(data, "status")["star"] == ("unpriced",)


def test_lines_lock_at_kickoff(client: TestClient, clock: Clock, data: Path) -> None:
    client.put(f"{STAR}/line", json={"line": 3.5})
    clock.now = KICKOFF
    for response in (
        client.put(f"{STAR}/line", json={"line": 4.5}),
        client.delete(f"{STAR}/line"),
    ):
        assert response.status_code == 409
        assert "No line was changed" in response.json()["detail"]
    assert query(data, "SELECT line FROM reception_lines") == [(3.5,)]


def test_lines_saved_by_two_clients_at_once_are_both_kept(client: TestClient, data: Path) -> None:
    start = threading.Barrier(2)

    def save(path: str) -> int:
        start.wait()
        return client.put(f"{path}/line", json={"line": 3.5}).status_code

    with ThreadPoolExecutor(2) as pool:
        assert list(pool.map(save, (STAR, BLANK))) == [200, 200]
    assert predictions(data, "line") == {"star": (3.5,), "blank": (3.5,)}


def test_csv_import_lists_skipped_rows(client: TestClient, data: Path) -> None:
    content = HEADER + "2024,18,Player star,3.5,,,book\n2024,18,Nobody,3.5,,,book\n"
    messages = client.post("/api/lines/import", content=content).json()["messages"]
    assert "row 3 (Nobody) skipped" in messages[0]["text"]
    assert messages[-1]["text"] == "1 lines saved, 1 rows skipped."
    assert predictions(data, "book_or_source")["star"] == ("book",)
    for content in ("season,week\n", ""):
        refused = client.post("/api/lines/import", content=content)
        assert refused.status_code == 422
        assert "lacks columns" in refused.json()["detail"]
    assert client.post("/api/lines/import", content=b"\xff\xfe\x00").status_code == 422


def test_large_uploads_are_refused(client: TestClient) -> None:
    def chunks() -> Iterator[bytes]:  # sent without announcing the length
        for _ in range(6):
            yield b"x" * 1024**2

    response = client.post("/api/lines/import", content=chunks())
    assert (response.status_code, response.json()) == (413, {"detail": "The limit is 5 MB."})


# Updates


def test_two_refreshes_at_once_make_one_run(data: Path, clock: Clock, source: FakeNflverse) -> None:
    go_on = threading.Event()

    def update(force: bool) -> store.RunRecord:
        assert force
        go_on.wait(10)
        return refresh(data, source, clock.now)

    app = create_app(Settings(data, data, HASH), schedule=False, update=update)
    with TestClient(app, headers=ORIGIN) as client:
        client.post("/api/login", json={"password": PASSWORD})
        assert client.get("/api/updates/current").json() is None
        with ThreadPoolExecutor(2) as pool:
            answers = list(pool.map(lambda _: client.post("/api/updates"), range(2)))
        assert [a.status_code for a in answers] == [202, 202]
        assert len({a.json()["id"] for a in answers}) == 1
        # The app stays usable: a line can be saved meanwhile.
        assert client.put(f"{STAR}/line", json={"line": 3.5}).status_code == 200
        assert client.get("/api/updates/current").json()["state"] == "running"
        go_on.set()
        done = wait_for_update(client)
        assert (done["state"], done["finished_at"]) == ("success", "2025-01-05T15:00:00Z")
        assert query(data, "SELECT count(*) FROM runs WHERE kind = 'run'") == [(1,)]
        assert predictions(data, "line")["star"] == (3.5,)
        assert client.post("/api/updates").json()["id"] != done["id"]
        assert wait_for_update(client)["state"] == "success"


def updater_for(tmp_path: Path, job: Callable[[bool], store.RunRecord]) -> Updater:
    return Updater(job, tmp_path)


def finished(updater: Updater) -> Any:
    assert updater._worker is not None
    updater._worker.join(10)
    return updater.current


def test_a_failed_update_is_reported_and_the_next_one_runs(tmp_path: Path) -> None:
    def fail(_: bool) -> store.RunRecord:
        raise OSError("no disk")

    updater = updater_for(tmp_path, fail)
    for _ in range(2):
        updater.start(force=True)
        update = finished(updater)
        assert (update.state, update.messages) == ("failed", ["OSError: no disk"])


def test_scheduled_updates_run_once_per_slot(tmp_path: Path, clock: Clock) -> None:
    forced: list[bool] = []

    def job(force: bool) -> store.RunRecord:
        forced.append(force)
        return store.RunRecord("run", clock.now, [], "skipped", warnings=["nothing done"])

    updater = updater_for(tmp_path, job)
    updater.start_if_due()  # the first start catches up
    assert finished(updater).state == "skipped"
    updater.start_if_due()
    assert forced == [False]
    updater_for(tmp_path, job).start_if_due()  # a restart does not repeat it
    assert forced == [False]
    clock.now += timedelta(hours=1)
    restarted = updater_for(tmp_path, job)
    restarted.start_if_due()
    finished(restarted)
    assert forced == [False, False]


def test_schedule_starts_with_the_app_and_stops_with_it(data: Path, clock: Clock) -> None:
    started = threading.Event()

    def job(force: bool) -> store.RunRecord:
        started.set()
        return store.RunRecord("run", clock.now, [], "success")

    app = create_app(Settings(data, data, HASH), update=job)
    with TestClient(app):
        assert started.wait(10)
    assert not app.state.updater._clock.is_alive()


# Times are UTC. Eastern is 5 hours behind in winter and 4 in summer.
@pytest.mark.parametrize(
    ("now", "slot"),
    [
        (datetime(2025, 1, 4, 16, 0), datetime(2025, 1, 4, 16)),  # Saturday 11:00
        (datetime(2025, 1, 4, 18, 59), datetime(2025, 1, 4, 16)),
        (datetime(2025, 1, 5, 18, 59), datetime(2025, 1, 5, 18)),  # Sunday, hourly
        (datetime(2025, 1, 5, 12, 59), datetime(2025, 1, 5, 1)),  # before 08:00: Saturday 20:00
        (datetime(2025, 1, 6, 12, 0), datetime(2025, 1, 6, 1)),  # Monday 07:00: Sunday 20:00
        (datetime(2024, 11, 3, 13, 0), datetime(2024, 11, 3, 13)),  # clocks went back: 08:00
        (datetime(2024, 11, 2, 12, 0), datetime(2024, 11, 2, 12)),  # the day before: 08:00
    ],
)
def test_slots_follow_eastern_time(now: datetime, slot: datetime) -> None:
    assert latest_slot(now) == slot
    assert is_due(None, now)
    assert is_due(slot - timedelta(seconds=1), now)
    assert not is_due(slot, now)
    assert is_due(now + timedelta(days=1), now)  # the clock had been wrong


# Starting


@pytest.mark.parametrize(
    ("password_hash", "problem"), [(None, "not set"), ("", "not set"), ("plain text", "damaged")]
)
def test_app_needs_a_password(data: Path, password_hash: str | None, problem: str) -> None:
    with pytest.raises(ValueError, match=problem):
        create_app(Settings(data, data, password_hash))


def test_app_needs_data(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="wr-props ingest"):
        create_app(Settings(tmp_path, tmp_path, HASH))


# Pages


def test_built_pages_are_served_without_opening_the_api(data: Path, tmp_path: Path) -> None:
    web = tmp_path / "web"
    (web / "assets").mkdir(parents=True)
    (web / "index.html").write_text("the page")
    (web / "assets" / "app-1a2b.js").write_text("the script")
    (tmp_path / "secret.txt").write_text("secret")
    app = create_app(Settings(data, data, HASH, web), schedule=False)
    with TestClient(app, headers=ORIGIN) as visitor:
        for path in (
            "/",
            "/weeks/2026/17",
            "/index.html",
            "/..%2Fsecret.txt",
            "/%2e%2e/secret.txt",
        ):
            response = visitor.get(path)
            assert (response.status_code, response.text) == (200, "the page"), path
            assert response.headers["Cache-Control"] == "no-cache"
        script = visitor.get("/assets/app-1a2b.js")
        assert script.text == "the script"
        assert "immutable" in script.headers["Cache-Control"]
        assert visitor.get("/assets/old.js").status_code == 404
        assert visitor.get("/api/no-such-route").status_code == 401
        visitor.post("/api/login", json={"password": PASSWORD})
        assert visitor.get("/api/no-such-route").status_code == 404
        assert visitor.get("/api/session").json() == {"signed_in": True}
