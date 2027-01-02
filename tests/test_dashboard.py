"""Tests for the charts and the Streamlit page."""

from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import charts
from conftest import StubModel
from test_ingest import FUTURE, G2
from test_scheduler import BEFORE, KICKOFF, predictions
from wr_props.db import store
from wr_props.models.scoring import run_score
from wr_props.services.receivers import load_game_log

APP = Path(__file__).parents[1] / "app" / "dashboard.py"


def test_chart_marks_results_and_draws_the_line(data: Path) -> None:
    log = load_game_log(data, "star", KICKOFF)
    fig = charts.reception_chart(log, 5.5, "light")
    assert [bar.name for bar in fig.data] == ["▲ Over", "▼ Under"]
    assert (fig.layout.shapes[0].y0, fig.layout.annotations[0].text) == (5.5, "Line 5.5")
    unpriced = charts.reception_chart(log, None, "dark")
    assert (len(unpriced.data), len(unpriced.layout.shapes)) == (1, 0)


# The page


@pytest.fixture
def page(data: Path, monkeypatch: pytest.MonkeyPatch) -> AppTest:
    """The dashboard, three hours before kickoff, with star selected."""
    monkeypatch.setenv("WR_PROPS_DATA_DIR", str(data))
    monkeypatch.setenv("WR_PROPS_MODEL_DIR", str(data))
    monkeypatch.setattr("wr_props.services.estimates.load_model", lambda _: StubModel())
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
