"""Tests for line import, scoring, the kickoff freeze, grading and the scheduled run."""

from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import polars as pl
import pytest

from test_ingest import FUTURE, FakeNflverse, player_row, query, roster_row, schedule_row
from test_ingest import snap_row as snap
from test_ingest import stats_row as stats
from wr_props.db import store
from wr_props.features.pipeline import run_features
from wr_props.ingest import nflverse
from wr_props.ingest.lines import import_lines, name_key, parse_line
from wr_props.ingest.pipeline import run_ingest
from wr_props.models.scoring import price, run_score
from wr_props.scheduler import runner
from wr_props.scheduler.runner import run_scheduled
from wr_props.scheduler.season import nfl_season, season_under_way

# FUTURE kicks off on Sunday 2025-01-05 at 18:00 UTC.
KICKOFF = datetime(2025, 1, 5, 18)
BEFORE = KICKOFF - timedelta(hours=3)
AFTER = KICKOFF + timedelta(hours=6)
HEADER = "season,week,player,line,team,player_id,book_or_source\n"


class StubModel:
    """P(over) = 0.9 at a line of 0.5, falling by 0.1 for each catch."""

    metadata = {"model": "stub", "trained_at": "2024-08-01T00:00:00Z", "target_season": 2024}

    def predict(self, rows: pl.DataFrame) -> np.ndarray:
        return np.asarray(0.95 - rows["line"].to_numpy() / 10)


@pytest.fixture
def source(monkeypatch: pytest.MonkeyPatch) -> FakeNflverse:
    monkeypatch.setattr("wr_props.models.scoring.load_model", lambda _: StubModel())
    return FakeNflverse()


@pytest.fixture
def data(source: FakeNflverse, tmp_path: Path) -> Path:
    """A database with features for star and blank, who both play in FUTURE."""
    run_ingest([2024], tmp_path, source)
    run_features(tmp_path)
    return tmp_path


def add_lines(data: Path, *rows: str, now: datetime = BEFORE) -> store.RunRecord:
    path = data / "lines.csv"
    path.write_text(HEADER + "\n".join(rows), encoding="utf-8")
    return import_lines(data, path, now)


def add_manual(data: Path, line: float, at: datetime) -> None:
    with store.connect(data / store.DB_FILENAME) as con:
        con.execute(
            "INSERT INTO reception_lines VALUES (2024, 18, ?, 'star', ?, 'manual', ?)",
            [FUTURE, line, at],
        )


def finish(source: FakeNflverse, receptions: int) -> None:
    """Play FUTURE: star catches ``receptions``, blank does not appear."""
    source.data[nflverse.SCHEDULES][2] = schedule_row(FUTURE, "2025-01-05", 20)
    source.data[nflverse.PLAYER_STATS].append(stats(FUTURE, "star", 12, receptions))
    source.data[nflverse.SNAP_COUNTS].append(snap(FUTURE, "pfr-star", 50))


def refresh(data: Path, source: FakeNflverse, now: datetime) -> store.RunRecord:
    return run_scheduled(data, data, force=True, now=now, fetch=source)


def predictions(data: Path, columns: str) -> dict[str, tuple[Any, ...]]:
    rows = query(data, f"SELECT player_id, {columns} FROM predictions ORDER BY player_id")
    return {row[0]: row[1:] for row in rows}


# Lines


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("A.J. Brown", "AJ Brown"),
        ("Marvin Harrison Jr.", "Marvin Harrison"),
        ("Amon-Ra St. Brown", "amon ra st brown"),
        ("José Núñez III", "Jose Nunez"),
    ],
)
def test_name_spellings_match(a: str, b: str) -> None:
    assert name_key(a) == name_key(b)


@pytest.mark.parametrize("text", ["", "abc", "4.25", "0", "-1.5", "11", "nan", "inf"])
def test_bad_lines_are_rejected(text: str) -> None:
    with pytest.raises(ValueError, match="line"):
        parse_line(text)


def test_import_keeps_good_rows_and_names_the_bad_ones(data: Path) -> None:
    run = add_lines(
        data,
        "2024,18,Player star,4.5,AAA,,book",
        "2024,18,,3.5,,blank,",
        "2024,17,Player star,5.5,,,",  # last week's file
        "2024,18,Player end,3.5,,,",  # a tight end
        "2024,18,Player star,4.5,BBB,,",
        "2024,18,Player star,4.2,,,",
        "2024,18,Player star,6.5,,,Manual",
        "2024,18,Player star,6.5,,,book",
    )
    assert run.status == "partial"
    assert run.row_counts["reception_lines"] == {"received": 2, "added": 2, "skipped": 6}
    assert [w.split()[1] for w in run.warnings] == ["4", "5", "6", "7", "8", "9"]
    saved = query(data, "SELECT player_id, line, book_or_source FROM reception_lines ORDER BY 1")
    assert saved == [("blank", 3.5, "csv"), ("star", 4.5, "book")]


def test_same_name_needs_a_team_or_id(source: FakeNflverse, tmp_path: Path) -> None:
    source.data[nflverse.PLAYERS].append(player_row("twin", "WR") | {"display_name": "Player star"})
    source.data[nflverse.WEEKLY_ROSTERS].append(roster_row("twin", "ACT"))
    run_ingest([2024], tmp_path, source)
    run_features(tmp_path)
    run = add_lines(tmp_path, "2024,18,Player star,4.5,AAA,,", "2024,18,Player star,4.5,,twin,")
    assert "several" in run.warnings[0]
    assert query(tmp_path, "SELECT player_id FROM reception_lines") == [("twin",)]


def test_lines_are_refused_after_kickoff(data: Path) -> None:
    run = add_lines(data, "2024,18,Player star,4.5,,,", now=KICKOFF)
    assert run.row_counts["reception_lines"]["received"] == 0


def test_missing_column_fails_and_is_logged(data: Path) -> None:
    path = data / "lines.csv"
    path.write_text("player,line\nPlayer star,4.5\n", encoding="utf-8")
    with pytest.raises(ValueError, match="season, week"):
        import_lines(data, path, BEFORE)
    assert query(data, "SELECT status FROM runs WHERE kind = 'lines'") == [("failed",)]


# Scoring


def test_whole_number_line_leaves_the_push_out() -> None:
    p_over, p_push = price(StubModel().predict, pl.DataFrame({"line": [4.5, 5.0]}))
    # P(6 or more) = 0.4 and P(5 or more) = 0.5, so exactly 5 has a chance of 0.1.
    assert p_over.tolist() == pytest.approx([0.5, 0.4 / 0.9])
    assert p_push.tolist() == pytest.approx([0.0, 0.1])


def test_wr_without_a_line_is_unpriced(data: Path) -> None:
    add_lines(data, "2024,18,Player star,3.5,,,")
    run = run_score(data, data, BEFORE)
    assert run.row_counts["predictions"] == {"received": 2, "added": 2, "removed": 0, "priced": 1}
    rows = predictions(data, "status, line, p_over, p_push, pick, baseline_p_over")
    assert rows["blank"] == ("unpriced", None, None, None, None, None)
    # Star caught 6 and 5 before, both over: (2 + 1) / (2 + 2).
    assert rows["star"] == ("priced", 3.5, pytest.approx(0.6), 0.0, "OVER", 0.75)


def test_prediction_shows_roster_and_injury_status(data: Path) -> None:
    run_score(data, data, BEFORE)
    rows = predictions(data, "roster_status, injury_status, injuries_fetched_at IS NOT NULL")
    assert rows == {"star": ("ACT", "Questionable", True), "blank": ("ACT", None, False)}


def test_manual_line_wins_then_the_newest(data: Path) -> None:
    hour = timedelta(hours=1)
    add_lines(data, "2024,18,Player star,6.5,,,a", now=BEFORE - 3 * hour)
    add_lines(data, "2024,18,Player star,5.5,,,b", now=BEFORE - 2 * hour)
    run_score(data, data, BEFORE)
    assert predictions(data, "line, book_or_source")["star"] == (5.5, "b")
    add_manual(data, 4.5, BEFORE - 4 * hour)
    run_score(data, data, BEFORE)
    assert predictions(data, "line, book_or_source")["star"] == (4.5, "manual")


def test_model_for_another_season_warns(data: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(StubModel, "metadata", StubModel.metadata | {"target_season": 2023})
    assert "2023" in run_score(data, data, BEFORE).warnings[0]


def test_wr_who_leaves_the_roster_is_withdrawn_before_kickoff_only(
    data: Path, source: FakeNflverse
) -> None:
    refresh(data, source, BEFORE)
    source.data[nflverse.WEEKLY_ROSTERS] = [roster_row("star", "ACT"), roster_row("blank", "INA")]
    refresh(data, source, BEFORE)
    assert set(predictions(data, "status")) == {"star"}
    source.data[nflverse.WEEKLY_ROSTERS] = [roster_row("star", "INA")]
    refresh(data, source, KICKOFF)
    assert set(predictions(data, "status")) == {"star"}


# Freeze and grading


def test_prediction_freezes_at_kickoff(data: Path, source: FakeNflverse) -> None:
    add_lines(data, "2024,18,Player star,3.5,,,")
    refresh(data, source, BEFORE)
    frozen = predictions(data, "*")
    add_manual(data, 8.5, BEFORE)
    refresh(data, source, KICKOFF)
    assert predictions(data, "*") == frozen
    finish(source, 7)
    refresh(data, source, AFTER)
    assert predictions(data, "*") == frozen


@pytest.mark.parametrize(
    ("line", "receptions", "expected"),
    [
        ("3.5", 7, (7, "over", True)),
        ("3.5", 2, (2, "under", False)),
        ("7", 7, (7, "push", None)),
    ],
)
def test_finished_game_is_graded(
    data: Path, source: FakeNflverse, line: str, receptions: int, expected: tuple[Any, ...]
) -> None:
    add_lines(data, f"2024,18,Player star,{line},,,", "2024,18,Player blank,0.5,,,")
    refresh(data, source, BEFORE)
    assert query(data, "SELECT count(*) FROM graded_outcomes") == [(0,)]
    finish(source, receptions)
    refresh(data, source, AFTER)
    sql = "SELECT player_id, receptions, result, hit FROM graded_outcomes ORDER BY player_id"
    assert query(data, sql) == [("blank", None, "void", None), ("star", *expected)]


def test_stat_correction_changes_the_grade(data: Path, source: FakeNflverse) -> None:
    add_lines(data, "2024,18,Player star,3.5,,,")
    refresh(data, source, BEFORE)
    finish(source, 4)
    refresh(data, source, AFTER)
    source.data[nflverse.PLAYER_STATS][-1]["receptions"] = 3
    run = refresh(data, source, AFTER)
    assert run.row_counts["graded_outcomes"]["added"] == 0
    assert query(data, "SELECT receptions, hit FROM graded_outcomes") == [(3, False)]


def test_absent_wr_is_not_voided_before_snap_counts_arrive(
    data: Path, source: FakeNflverse
) -> None:
    add_lines(data, "2024,18,Player blank,0.5,,,", "2024,18,Player star,3.5,,,")
    refresh(data, source, BEFORE)
    finish(source, 7)
    late = source.data[nflverse.SNAP_COUNTS].pop()
    refresh(data, source, AFTER)
    assert query(data, "SELECT player_id FROM graded_outcomes") == [("star",)]
    source.data[nflverse.SNAP_COUNTS].append(late)
    refresh(data, source, AFTER)
    assert query(data, "SELECT count(*) FROM graded_outcomes") == [(2,)]


def test_prediction_made_after_the_real_kickoff_is_not_graded(
    data: Path, source: FakeNflverse
) -> None:
    add_lines(data, "2024,18,Player star,3.5,,,")
    refresh(data, source, BEFORE)
    finish(source, 7)
    # The league moved the game to Saturday and we found out too late.
    source.data[nflverse.SCHEDULES][2]["gameday"] = "2025-01-04"
    refresh(data, source, AFTER)
    assert query(data, "SELECT count(*) FROM graded_outcomes") == [(0,)]


# The season check and the scheduled run


@pytest.mark.parametrize(
    ("now", "expected"),
    [
        (datetime(2024, 8, 29, 16), False),
        (datetime(2024, 9, 1, 18), True),  # a week before the first game
        (datetime(2024, 10, 1, 18), True),  # a Tuesday
        (datetime(2024, 10, 2, 18), True),  # a Wednesday
        (datetime(2025, 1, 8, 18), True),  # three days after the last game
        (datetime(2025, 1, 8, 19), False),
        (datetime(2025, 9, 7, 18), False),  # a season with no saved schedule
    ],
)
def test_every_day_of_the_season_counts(now: datetime, expected: bool) -> None:
    kickoffs = [datetime(2024, 9, 8, 18), KICKOFF]
    games = pl.DataFrame({"season": [2024, 2024], "kickoff_utc": kickoffs})
    assert season_under_way(games, now) == expected


def test_january_belongs_to_the_previous_season() -> None:
    assert nfl_season(datetime(2025, 1, 5)) == 2024
    assert nfl_season(datetime(2025, 9, 5)) == 2025


def test_run_is_idempotent(data: Path, source: FakeNflverse) -> None:
    add_lines(data, "2024,18,Player star,3.5,,,")
    first = run_scheduled(data, data, now=BEFORE, fetch=source)
    # When injuries were last fetched does change.
    columns = "* EXCLUDE (injuries_fetched_at)"
    before = predictions(data, columns)
    second = run_scheduled(data, data, now=BEFORE, fetch=source)
    assert (first.status, second.status) == ("success", "success")
    assert first.row_counts["predictions"]["added"] == 2
    assert {c.get("added", 0) for c in second.row_counts.values()} == {0}
    assert predictions(data, columns) == before
    assert query(data, "SELECT status FROM runs WHERE kind = 'run'") == [("success",)] * 2


def test_off_season_run_is_a_logged_no_op(data: Path, source: FakeNflverse) -> None:
    source.calls.clear()
    run = run_scheduled(data, data, now=datetime(2025, 6, 5, 18), fetch=source)
    assert run.status == "skipped"
    assert source.calls == []
    assert query(data, "SELECT count(*) FROM predictions") == [(0,)]
    assert query(data, "SELECT status FROM runs WHERE kind = 'run'") == [("skipped",)]


def test_finished_season_is_skipped_unless_a_new_round_appears(
    data: Path, source: FakeNflverse
) -> None:
    sunday = datetime(2025, 1, 12, 15)
    assert run_scheduled(data, data, now=sunday, fetch=source).status == "skipped"
    playoff = schedule_row("2024_19_AAA_BBB", "2025-01-12", None)
    source.data[nflverse.SCHEDULES].append(playoff)
    assert run_scheduled(data, data, now=sunday, fetch=source).status == "success"


def test_failed_download_is_recorded_and_saved_data_is_still_scored(
    data: Path, source: FakeNflverse
) -> None:
    del source.data[nflverse.PLAYER_STATS]
    run = run_scheduled(data, data, now=BEFORE, fetch=source)
    assert run.status == "partial"
    assert run.sources["ingest"] == "failed"
    assert run.row_counts["predictions"]["added"] == 2
    kinds = query(data, "SELECT kind, status, error FROM runs WHERE status != 'success'")
    assert {k[:2] for k in kinds} == {("ingest", "failed"), ("run", "partial")}
    assert all("player_stats" in k[2] for k in kinds)


def test_failed_optional_source_makes_the_run_partial(data: Path, source: FakeNflverse) -> None:
    del source.data[nflverse.INJURIES]
    run = run_scheduled(data, data, now=BEFORE, fetch=source)
    assert run.status == "partial"
    assert run.sources["injuries_2024"].startswith("failed")


def test_run_that_cannot_score_is_failed(
    data: Path, source: FakeNflverse, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*_: object) -> None:
        raise ValueError("bad features")

    monkeypatch.setattr(runner, "run_features", fail)
    run = run_scheduled(data, data, now=BEFORE, fetch=source)
    assert run.status == "failed"
    assert run.error is not None and "bad features" in run.error
    assert query(data, "SELECT count(*) FROM predictions") == [(0,)]


def test_run_needs_earlier_seasons_first(source: FakeNflverse, tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="ingest"):
        run_scheduled(tmp_path, tmp_path, force=True, fetch=source)
    assert not list(tmp_path.iterdir())


def test_past_games_are_never_predicted(data: Path) -> None:
    run_score(data, data, BEFORE)
    assert query(data, "SELECT DISTINCT game_id FROM predictions") == [(FUTURE,)]
