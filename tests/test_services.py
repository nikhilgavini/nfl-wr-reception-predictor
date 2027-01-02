"""Tests for manual lines and the services behind the app."""

import subprocess
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

from conftest import StubModel
from test_ingest import FUTURE, FakeNflverse, query
from test_scheduler import AFTER, BEFORE, KICKOFF, add_lines, finish, predictions, refresh
from wr_props.db import store
from wr_props.ingest.lines import save_manual_line
from wr_props.models.scoring import run_score
from wr_props.services import actions
from wr_props.services.estimates import (
    Estimate,
    estimate,
    load_open_row,
    saved_estimate,
    worst_odds,
)
from wr_props.services.receivers import (
    AVERAGES,
    WINDOWS,
    Receiver,
    load_game_log,
    load_pre_game,
    load_receivers,
)
from wr_props.services.status import load_sync_status
from wr_props.services.text import american_odds, eastern
from wr_props.services.track_record import load_track_record, summarize
from wr_props.services.weeks import default_week, load_weeks


def board(data: Path, now: datetime) -> dict[str, Receiver]:
    return {wr.player_id: wr for wr in load_receivers(data, 2024, 18, now)}


# Manual lines


def test_manual_line_is_saved_replaced_and_removed(data: Path) -> None:
    add_lines(data, "2024,18,Player star,5.5,,,book")
    sql = "SELECT line, book_or_source FROM reception_lines ORDER BY 2"
    save_manual_line(data, FUTURE, "star", 4.5, BEFORE)
    save_manual_line(data, FUTURE, "star", 6.5, BEFORE)
    assert query(data, sql) == [(5.5, "book"), (6.5, "manual")]
    run_score(data, data, BEFORE)
    assert predictions(data, "line, book_or_source")["star"] == (6.5, "manual")
    save_manual_line(data, FUTURE, "star", None, BEFORE)
    assert query(data, sql) == [(5.5, "book")]
    assert query(data, "SELECT count(*) FROM runs WHERE kind = 'lines'") == [(4,)]


@pytest.mark.parametrize("line", [4.5, None])
def test_manual_line_cannot_change_after_kickoff(
    data: Path,
    line: float | None,
) -> None:
    save_manual_line(data, FUTURE, "star", 3.5, BEFORE)
    with pytest.raises(ValueError, match="still to start"):
        save_manual_line(data, FUTURE, "star", line, KICKOFF)
    assert query(data, "SELECT line FROM reception_lines") == [(3.5,)]


def test_bad_manual_line_is_refused(data: Path) -> None:
    with pytest.raises(ValueError, match="whole or half"):
        save_manual_line(data, FUTURE, "star", 4.3, BEFORE)
    assert query(data, "SELECT count(*) FROM reception_lines") == [(0,)]


# Reading


def test_default_week_is_the_next_one_to_play(data: Path) -> None:
    weeks = load_weeks(data)
    assert default_week(weeks, BEFORE).week == 18
    assert default_week(weeks, datetime(2024, 11, 1)).week == 10
    assert default_week(weeks, AFTER).week == 18


def test_what_if_matches_scoring_and_is_not_saved(data: Path) -> None:
    row = load_open_row(data, FUTURE, "star", BEFORE)
    what_if = estimate(StubModel(), row, 5.0)  # type: ignore[arg-type]
    assert query(data, "SELECT count(*) FROM reception_lines") == [(0,)]
    save_manual_line(data, FUTURE, "star", 5.0, BEFORE)
    run_score(data, data, BEFORE)
    assert saved_estimate(board(data, BEFORE)["star"]) == what_if


def test_open_row_is_empty_after_kickoff(data: Path) -> None:
    assert load_open_row(data, FUTURE, "star", KICKOFF).is_empty()


def test_without_a_model_the_baseline_is_used(data: Path) -> None:
    row = load_open_row(data, FUTURE, "star", BEFORE)
    result = estimate(None, row, 3.5)
    assert (result.p_over, result.edge) == (0.75, 0)


@pytest.mark.parametrize(
    ("p_over", "pick", "edge", "tier"),
    [
        (0.58, "OVER", 0.08, "Confident"),
        (0.42, "UNDER", 0.08, "Confident"),
        (0.45, "UNDER", 0.05, "Lean"),
        (0.51, "OVER", 0.01, "Toss-up"),
    ],
)
def test_edge_and_tier_follow_the_pick(p_over: float, pick: str, edge: float, tier: str) -> None:
    result = Estimate(4.5, p_over, 0, 0.5)
    assert (result.pick, result.edge, result.tier) == (pick, pytest.approx(edge), tier)


def test_game_log_stops_before_the_selected_game(
    data: Path,
    source: FakeNflverse,
) -> None:
    finish(source, 7)
    refresh(data, source, AFTER)
    log = load_game_log(data, "star", KICKOFF)
    assert [g.receptions for g in log] == [6, 5]
    # 9 of the team's 14 targets, and 7 of 7.
    assert [g.target_share for g in log] == pytest.approx([9 / 14, 1.0])
    assert [g.result(5.0) for g in log] == ["over", "push"]
    assert log[0].result(6.5) == "under"


def test_scratched_wr_stays_on_the_board(
    data: Path,
    source: FakeNflverse,
) -> None:
    add_lines(data, "2024,18,Player blank,0.5,,,")
    refresh(data, source, BEFORE)
    finish(source, 7)
    refresh(data, source, AFTER)
    rows = board(data, AFTER)
    assert (rows["blank"].result, rows["blank"].receptions) == ("void", None)
    assert rows["star"].receptions == 7


def test_track_record_leaves_out_pushes_and_voids(
    data: Path,
    source: FakeNflverse,
) -> None:
    add_lines(data, "2024,18,Player star,3.5,,,", "2024,18,Player blank,0.5,,,")
    refresh(data, source, BEFORE)
    finish(source, 7)
    refresh(data, source, AFTER)
    graded = load_track_record(data, 2024)
    result = summarize(graded)
    assert (len(graded), result.games, result.voids, result.hit_rate) == (2, 1, 1, 1.0)
    assert result.brier == pytest.approx(0.4**2)
    assert result.log_loss == pytest.approx(-np.log(0.6))
    assert summarize([g for g in graded if g.result == "void"]).games == 0


def test_sync_status(data: Path, source: FakeNflverse) -> None:
    def log(status: str, kind: str = "run") -> None:
        run = store.RunRecord(kind, BEFORE, [2024], status, warnings=["a warning"])
        with store.database(data / store.DB_FILENAME).write() as con:
            con.execute("DELETE FROM runs")
            store.record_run(con, run, BEFORE)
            store.record_run(con, store.RunRecord("ingest", BEFORE, [], "success"), BEFORE)

    def label(now: datetime = BEFORE) -> str:
        return load_sync_status(data, now).label

    log("success")
    assert label() == "Up to date"
    assert label(BEFORE + timedelta(hours=25)) == "Out of date"
    assert label(datetime(2025, 6, 1)) == "Off-season"
    assert load_sync_status(data, BEFORE).last_sync == BEFORE
    log("partial")
    assert label() == "Partly updated"
    assert load_sync_status(data, BEFORE).messages == ["a warning"]
    log("failed")
    assert label() == "Last update failed"


def test_lines_saved_at_once_are_all_kept_and_scored(data: Path, source: FakeNflverse) -> None:
    def save(player: str) -> None:
        save_manual_line(data, FUTURE, player, 3.5, BEFORE)
        run_score(data, data, BEFORE)

    with ThreadPoolExecutor(8) as pool:
        jobs = [pool.submit(save, player) for player in ("star", "blank")]
        reads = [pool.submit(load_weeks, data) for _ in range(12)]
        for job in jobs:
            job.result()
        assert all(read.result() for read in reads)
    assert predictions(data, "line") == {"star": (3.5,), "blank": (3.5,)}


def test_pre_game_averages(data: Path) -> None:
    values = load_pre_game(data, FUTURE, "star")
    assert values is not None
    assert values.averages["receptions"]["l3"] == 5.5
    assert set(values.averages) == set(AVERAGES)
    # Every average has at least one window, so a renamed feature cannot go unnoticed.
    columns = {row[0] for row in query(data, "DESCRIBE features")}
    assert all(any(f"{name}_{w}" in columns for w in WINDOWS) for name in AVERAGES)
    assert load_pre_game(data, FUTURE, "nobody") is None


def test_eastern_time() -> None:
    assert eastern(KICKOFF) == "Sun, Jan 5, 1:00 PM ET"


@pytest.mark.parametrize(
    ("probability", "odds"),
    [
        (0.6, "-150"),
        (0.574, "-134"),  # exactly -134.7; -135 would need more than 57.4%
        (0.501, "+100"),
        (0.5, "+100"),
        (0.43, "+133"),  # exactly +132.6
        (0.4, "+150"),
        (0.0, "n/a"),
        (1.0, "n/a"),
    ],
)
def test_worst_odds(probability: float, odds: str) -> None:
    assert american_odds(worst_odds(probability)) == odds


# Actions


def test_a_refused_line_is_reported_not_raised(data: Path) -> None:
    star = board(data, BEFORE)["star"]  # the game is long over by the real clock
    change = actions.save_line(data, data, star, 3.5)
    (message,) = change.messages
    assert not change.saved
    assert message.level == "error"
    assert "No line was changed" in message.text
    (message,) = actions.import_csv(data, data, b"season,week\n").messages
    assert "lacks columns" in message.text


def test_a_saved_line_survives_a_failed_scoring(
    data: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*_: object) -> None:
        raise ValueError("no model")

    monkeypatch.setattr(store, "utc_now", lambda: BEFORE)
    monkeypatch.setattr(actions, "run_score", fail)
    change = actions.save_line(data, data, board(data, BEFORE)["star"], 3.5)
    (message,) = change.messages
    assert change.saved
    assert message.level == "error"
    assert "Saved 3.5" in message.text and "no model" in message.text
    assert query(data, "SELECT line FROM reception_lines") == [(3.5,)]


@pytest.mark.parametrize(("code", "level"), [(0, "success"), (2, "warning"), (1, "error")])
def test_update_outcome_follows_the_exit_code(
    code: int, level: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    done = subprocess.CompletedProcess([], code, stdout="", stderr="WARNING: look here")
    monkeypatch.setattr(subprocess, "run", lambda *_, **__: done)
    message = actions.run_update(tmp_path, tmp_path)
    assert message.level == level
    assert ("look here" in message.text) == (code != 0)
