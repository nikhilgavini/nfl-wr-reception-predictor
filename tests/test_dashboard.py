"""Tests for manual lines, the dashboard's data layer and the page itself."""

from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import polars as pl
import pytest
from streamlit.testing.v1 import AppTest

import charts
import queries
from conftest import StubModel
from test_ingest import FUTURE, G2, FakeNflverse, query
from test_scheduler import (
    AFTER,
    BEFORE,
    KICKOFF,
    add_lines,
    finish,
    predictions,
    refresh,
)
from wr_props.db import store
from wr_props.ingest.lines import save_manual_line
from wr_props.models.scoring import run_score

APP = Path(__file__).parents[1] / "app" / "dashboard.py"


def board(data: Path, now: datetime) -> dict[str, dict[str, object]]:
    rows = queries.load_board(data, 2024, 18, now).to_dicts()
    return {row["player_id"]: row for row in rows}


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


# Data layer


def test_default_week_is_the_next_one_to_play(data: Path) -> None:
    weeks = queries.load_weeks(data)
    assert queries.default_week(weeks, BEFORE) == (2024, 18)
    assert queries.default_week(weeks, datetime(2024, 11, 1)) == (2024, 10)
    assert queries.default_week(weeks, AFTER) == (2024, 18)


def test_what_if_matches_scoring_and_is_not_saved(data: Path) -> None:
    row = queries.load_open_row(data, FUTURE, "star", BEFORE)
    what_if = queries.estimate(StubModel(), row, 5.0)  # type: ignore[arg-type]
    assert query(data, "SELECT count(*) FROM reception_lines") == [(0,)]
    save_manual_line(data, FUTURE, "star", 5.0, BEFORE)
    run_score(data, data, BEFORE)
    assert queries.saved_estimate(board(data, BEFORE)["star"]) == what_if


def test_open_row_is_empty_after_kickoff(data: Path) -> None:
    assert queries.load_open_row(data, FUTURE, "star", KICKOFF).is_empty()


def test_without_a_model_the_baseline_is_used(data: Path) -> None:
    row = queries.load_open_row(data, FUTURE, "star", BEFORE)
    result = queries.estimate(None, row, 3.5)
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
    result = queries.Estimate(4.5, p_over, 0, 0.5)
    assert (result.pick, result.edge, result.tier) == (pick, pytest.approx(edge), tier)


def test_game_log_stops_before_the_selected_game(
    data: Path,
    source: FakeNflverse,
) -> None:
    finish(source, 7)
    refresh(data, source, AFTER)
    log = queries.load_game_log(data, "star", KICKOFF)
    assert log["receptions"].to_list() == [6, 5]
    # 9 of the team's 14 targets, and 7 of 7.
    assert log["target_share"].to_list() == pytest.approx([9 / 14, 1.0])
    assert queries.with_results(log, 5.0)["result"].to_list() == ["over", "push"]


def test_scratched_wr_stays_on_the_board(
    data: Path,
    source: FakeNflverse,
) -> None:
    add_lines(data, "2024,18,Player blank,0.5,,,")
    refresh(data, source, BEFORE)
    finish(source, 7)
    refresh(data, source, AFTER)
    rows = board(data, AFTER)
    assert (rows["blank"]["result"], rows["blank"]["receptions"]) == ("void", None)
    assert rows["star"]["receptions"] == 7


def test_track_record_leaves_out_pushes_and_voids(
    data: Path,
    source: FakeNflverse,
) -> None:
    add_lines(data, "2024,18,Player star,3.5,,,", "2024,18,Player blank,0.5,,,")
    refresh(data, source, BEFORE)
    finish(source, 7)
    refresh(data, source, AFTER)
    graded = queries.load_track_record(data, 2024)
    result = queries.summarize(graded)
    assert (graded.height, result["games"], result["void"], result["hit_rate"]) == (2, 1, 1, 1.0)
    assert result["brier"] == pytest.approx(0.4**2)
    assert result["log_loss"] == pytest.approx(-np.log(0.6))
    assert queries.summarize(graded.filter(pl.col("result") == "void"))["games"] == 0


def test_sync_status(data: Path, source: FakeNflverse) -> None:
    def log(status: str, kind: str = "run") -> None:
        run = store.RunRecord(kind, BEFORE, [2024], status, warnings=["a warning"])
        with store.connect(data / store.DB_FILENAME) as con:
            con.execute("DELETE FROM runs")
            store.record_run(con, run, BEFORE)
            store.record_run(con, store.RunRecord("ingest", BEFORE, [], "success"), BEFORE)

    def label(now: datetime = BEFORE) -> str:
        return queries.load_sync_status(data, now).label

    log("success")
    assert label() == "Up to date"
    assert label(BEFORE + timedelta(hours=25)) == "Out of date"
    assert label(datetime(2025, 6, 1)) == "Off-season"
    assert queries.load_sync_status(data, BEFORE).last_sync == BEFORE
    log("partial")
    assert label() == "Partly updated"
    assert queries.load_sync_status(data, BEFORE).messages == ["a warning"]
    log("failed")
    assert label() == "Last update failed"


def test_reads_wait_while_another_thread_writes(data: Path) -> None:
    from concurrent.futures import ThreadPoolExecutor

    def write() -> None:
        with queries.DB_LOCK:
            save_manual_line(data, FUTURE, "star", 3.5, BEFORE)

    with ThreadPoolExecutor(8) as pool:
        jobs = [
            pool.submit(write if i % 3 == 0 else lambda: queries.load_weeks(data))
            for i in range(24)
        ]
        for job in jobs:
            job.result()


def test_eastern_time() -> None:
    assert queries.eastern(KICKOFF) == "Sun, Jan 5, 1:00 PM ET"


def test_chart_marks_results_and_draws_the_line(data: Path) -> None:
    log = queries.load_game_log(data, "star", KICKOFF)
    fig = charts.reception_chart(log, 5.5, "light")
    assert [bar.name for bar in fig.data] == ["▲ Over", "▼ Under"]
    assert (fig.layout.shapes[0].y0, fig.layout.annotations[0].text) == (5.5, "Line 5.5")
    unpriced = charts.reception_chart(log, None, "dark")
    assert (len(unpriced.data), len(unpriced.layout.shapes)) == (1, 0)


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
    assert queries.worst_odds(probability) == odds


# The page


@pytest.fixture
def page(data: Path, monkeypatch: pytest.MonkeyPatch) -> AppTest:
    """The dashboard, three hours before kickoff, with star selected."""
    monkeypatch.setenv("WR_PROPS_DATA_DIR", str(data))
    monkeypatch.setenv("WR_PROPS_MODEL_DIR", str(data))
    monkeypatch.setattr("wr_props.models.artifact.load_model", lambda _: StubModel())
    monkeypatch.setattr(store, "utc_now", lambda: BEFORE)
    monkeypatch.setattr(StubModel, "metadata", StubModel.metadata | {"backtest": {}})
    (data / "model.joblib").touch()
    run_score(data, data, BEFORE)
    app = AppTest.from_file(APP, default_timeout=30).run()
    select(app, "Wide receiver", (FUTURE, "star"))
    return app


def select(app: AppTest, label: str, value: object) -> None:
    next(box for box in app.selectbox if box.label == label).set_value(value).run()
    assert not app.exception


def text(app: AppTest) -> str:
    return "\n".join(str(e.value) for e in (*app.markdown, *app.caption, *app.success, *app.error))


def metrics(app: AppTest) -> dict[str, str]:
    return {m.label: m.value for m in app.metric}


def press(app: AppTest, label: str) -> None:
    next(b for b in app.button if b.label == label).click().run()
    assert not app.exception


def test_page_shows_an_unpriced_wr(page: AppTest) -> None:
    assert "none (unpriced)" in text(page)
    assert "Unpriced: enter a line" in text(page)
    assert "Not financial or betting advice" in text(page)
    assert "Questionable, Limited" in text(page)
    assert "Calibrated probability" not in metrics(page)


def test_page_prices_a_what_if_then_saves_and_removes_it(
    page: AppTest,
    data: Path,
) -> None:
    page.number_input[0].set_value(3.5).run()
    assert not page.exception
    assert "What-if" in text(page)
    assert metrics(page)["Calibrated probability"] == "60%"
    assert metrics(page)["Worst odds to bet"] == "-150"
    assert metrics(page)["Edge vs. baseline"] == "-15 pts"
    assert metrics(page)["Over 3.5, Last 5"] == "2 of 2"
    assert predictions(data, "status")["star"] == ("unpriced",)
    press(page, "Save line")
    assert "Saved 3.5" in text(page)
    assert "Saved prediction from" in text(page)
    assert predictions(data, "line, book_or_source")["star"] == (3.5, "manual")
    press(page, "Remove line")
    assert predictions(data, "status")["star"] == ("unpriced",)


def test_page_rejects_an_uneven_line(page: AppTest) -> None:
    page.number_input[0].set_value(4.3).run()
    assert "not a whole or half number" in text(page)
    assert "Calibrated probability" not in metrics(page)


def test_page_imports_a_csv(page: AppTest, data: Path) -> None:
    csv = b"season,week,player,line\n2024,18,Player star,4.5\n2024,18,Nobody,4.5\n"
    page.file_uploader[0].upload("mine.csv", csv, "text/csv")
    press(page, "Import lines")
    assert predictions(data, "line, book_or_source")["star"] == (4.5, "csv")
    assert any("Nobody" in w.value for w in page.warning)


def test_page_does_not_price_a_started_game(
    page: AppTest,
    data: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page.number_input[0].set_value(3.5).run()
    press(page, "Save line")
    monkeypatch.setattr(store, "utc_now", lambda: KICKOFF)
    page.run()
    assert "Frozen at kickoff" in text(page)
    assert not [b for b in page.button if b.label == "Save line"]
    page.number_input[0].set_value(5.5).run()
    assert "froze at kickoff with a line of 3.5" in text(page)
    assert "Calibrated probability" not in metrics(page)


def test_page_shows_a_past_week(page: AppTest) -> None:
    select(page, "Week", 10)
    # Star stays selected.
    assert next(b.value for b in page.selectbox if b.label == "Wide receiver") == (G2, "star")
    assert "Final result: **5 catches**" in text(page)
    assert "No prediction was made" in text(page)


def test_page_without_a_database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WR_PROPS_DATA_DIR", str(tmp_path))
    app = AppTest.from_file(APP, default_timeout=30).run()
    assert not app.exception
    assert "No database" in app.error[0].value
