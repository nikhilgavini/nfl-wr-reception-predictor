"""Tests for the training grid, splits, models, backtest and saved artifacts."""

import json
import math
import shutil
from pathlib import Path

import numpy as np
import polars as pl
import pytest
from polars.testing import assert_frame_equal

from test_features import build, game, save, team_game, wr_game
from wr_props.cli import main
from wr_props.db import store
from wr_props.features.pipeline import run_features
from wr_props.models import backtest as bt
from wr_props.models.artifact import (
    MANIFEST_FILE,
    METADATA_FILE,
    MODEL_FILE,
    ColumnMismatchError,
    TrainedModel,
    load_model,
    model_folder,
    save_model,
)
from wr_props.models.estimators import (
    BLEND,
    CANDIDATES,
    SINGLE_MODELS,
    baseline_over,
    fit_candidates,
    monotonic_violations,
    predict_over,
)
from wr_props.models.grid import (
    MODEL_COLUMNS,
    add_line_features,
    build_grid,
    full_line_range,
    played_rows,
)
from wr_props.models.pipeline import LATEST_DIR, REPORT_FILE
from wr_props.models.splits import Split, split_for, walk_forward

Tables = dict[str, pl.DataFrame]
SEASONS = range(2020, 2025)


@pytest.fixture(scope="module")
def tables() -> Tables:
    """Five seasons of four teams with four WRs each, whose roles change every season."""
    rng = np.random.default_rng(7)
    games, players, teams = [], [], []
    names = ("AAA", "BBB", "CCC", "DDD")
    for season in SEASONS:
        role = {f"{t}{i}": rng.uniform(1, 11) for t in names for i in range(4)}
        for week in range(1, 13):
            order = rng.permutation(names).tolist()
            for home, away in (order[:2], order[2:]):
                g = game(season, week, home, away)
                games.append(g)
                for team in (home, away):
                    teams.append(team_game(g, team, 35, 33))
                    for i in range(4):
                        targets = int(rng.poisson(role[f"{team}{i}"]))
                        catches = int(rng.binomial(targets, 0.65))
                        snaps = min(1.0, role[f"{team}{i}"] / 11)
                        players.append(wr_game(g, f"{team}{i}", team, targets, catches, snaps))
    return {
        "games": pl.DataFrame(games),
        "player_games": pl.DataFrame(players),
        "team_games": pl.DataFrame(teams),
    }


def rows_from(tables: Tables) -> pl.DataFrame:
    return played_rows(build(tables), tables["player_games"], tables["games"])


@pytest.fixture(scope="module")
def rows(tables: Tables) -> pl.DataFrame:
    return rows_from(tables)


@pytest.fixture(scope="module")
def result(rows: pl.DataFrame) -> bt.Backtest:
    return bt.run_backtest(rows)


@pytest.fixture(scope="module", params=CANDIDATES)
def model(request: pytest.FixtureRequest, rows: pl.DataFrame) -> TrainedModel:
    grid = build_grid(rows)
    fitted = fit_candidates(
        grid.filter(pl.col("season") < 2023), grid.filter(pl.col("season") == 2023)
    )
    return TrainedModel(fitted[request.param], MODEL_COLUMNS, {"model": request.param})


def one_row(average: float | None, receptions: int = 4) -> pl.DataFrame:
    return pl.DataFrame(
        {"game_id": ["g"], "player_id": ["p"], "receptions": [receptions]}
        | {"receptions_l10": pl.Series([average], dtype=pl.Float64)}
    )


@pytest.mark.parametrize(
    ("average", "lines", "headline"),
    [
        (4.2, [1.5, 2.5, 3.5, 4.5, 5.5, 6.5, 7.5], 4.5),
        (3.8, [0.5, 1.5, 2.5, 3.5, 4.5, 5.5, 6.5], 3.5),
        (4.0, [1.5, 2.5, 3.5, 4.5, 5.5, 6.5, 7.5], 4.5),
        (0.0, [0.5, 1.5, 2.5, 3.5], 0.5),
        (None, [0.5, 1.5, 2.5, 3.5], 0.5),
        (12.0, [7.5, 8.5, 9.5, 10.5], 10.5),
    ],
)
def test_lines_surround_the_lagged_average(
    average: float | None, lines: list[float], headline: float
) -> None:
    grid = build_grid(one_row(average))
    assert grid["line"].to_list() == lines
    assert grid.filter("is_headline")["line"].to_list() == [headline]
    assert grid["weight"].sum() == pytest.approx(1)
    assert grid["y_over"].to_list() == [int(line < 4) for line in lines]


def test_lines_do_not_depend_on_the_result() -> None:
    low, high = (build_grid(one_row(3.0, receptions)) for receptions in (0, 15))
    assert_frame_equal(low.drop("receptions", "y_over"), high.drop("receptions", "y_over"))


def test_recent_receptions_are_the_ten_games_before(tables: Tables, rows: pl.DataFrame) -> None:
    mine = rows.filter(player_id="AAA0").sort("kickoff_utc")
    history = mine["receptions"].to_list()
    assert mine["recent"][0] is None
    for i in (1, 5, 30):
        assert mine["recent"][i].to_list() == history[max(0, i - 10) : i][::-1]


def test_missing_features_fail(tables: Tables) -> None:
    with pytest.raises(ValueError, match="have no features"):
        played_rows(build(tables).head(5), tables["player_games"], tables["games"])


def test_walk_forward_only_looks_back() -> None:
    assert walk_forward([2019, 2016, 2017, 2018, 2020]) == [
        Split((2016, 2017), 2018, 2019),
        Split((2016, 2017, 2018), 2019, 2020),
    ]
    for seasons in ([2017, 2018], [2015, 2016, 2017]):
        with pytest.raises(ValueError, match="predicting 2019"):
            split_for(seasons, 2019)


def test_baselines_match_hand_computed_values() -> None:
    rows = pl.DataFrame(
        {"line": [2.5, 2.5, 0.5], "receptions_l10": [2.0, None, 0.0], "recent": [[1, 3, 2], [], []]}
    ).with_columns(recent=pl.when(pl.col("receptions_l10") == 2).then("recent"))
    assert baseline_over("hit_rate", rows).tolist() == pytest.approx([2 / 5, 1 / 2, 1 / 2])
    poisson = [1 - math.exp(-m) * (1 + m + m * m / 2) for m in (2.0, 0.7)]
    assert baseline_over("poisson", rows).tolist() == pytest.approx([*poisson, 0.01])


def test_probability_never_rises_with_the_line(model: TrainedModel, rows: pl.DataFrame) -> None:
    lines = full_line_range(rows.head(1))["line"].to_list()
    assert lines == [i + 0.5 for i in range(11)]
    assert monotonic_violations(model.estimator, rows) == 0
    p = model.predict(full_line_range(rows.tail(1)))
    assert p[0] - p[-1] > 0.3


def test_violations_are_counted(rows: pl.DataFrame) -> None:
    class Rising:
        def predict_proba(self, x: np.ndarray) -> np.ndarray:
            p = x[:, MODEL_COLUMNS.index("line")] / 20
            return np.column_stack([1 - p, p])

    assert monotonic_violations(Rising(), rows.head(9)) == 9


def test_scores_match_hand_computed_values() -> None:
    m = bt.score(np.array([1, 0, 1, 0]), np.array([0.8, 0.7, 0.5, 0.42]))
    assert m["log_loss"] == pytest.approx(-np.log([0.8, 0.3, 0.5, 0.58]).mean())
    assert m["brier"] == pytest.approx(np.mean([0.04, 0.49, 0.25, 0.1764]))
    assert m["roc_auc"] == 0.75
    assert (m["confident"], m["confident_hit_rate"]) == (3, 2 / 3)
    assert (m["under_rate"], m["over_picks"], m["over_hit_rate"]) == (0.5, 2, 0.5)
    curve = bt.calibration_curve(np.array([1, 0, 1]), np.array([0.62, 0.68, 1.0]))
    assert [(b["from"], b["games"], b["actual"]) for b in curve] == [(0.6, 2, 0.5), (0.9, 1, 1.0)]


def test_backtest_covers_every_game_and_metric(result: bt.Backtest, rows: pl.DataFrame) -> None:
    assert result.predictions.height == rows.filter(pl.col("season") >= 2023).height
    assert result.predictions.select("game_id", "player_id").is_unique().all()
    assert set(result.metrics["all"]) == {*CANDIDATES, *bt.REFERENCES}
    assert result.violations == dict.fromkeys(CANDIDATES, 0)
    report = bt.render_report(result)
    for text in ("ROC-AUC", "Log loss", "Brier", "Hit rate", "hit_rate", "poisson", "Calibration"):
        assert text in report


def test_blend_is_the_average_of_the_single_models(result: bt.Backtest) -> None:
    logistic, boosted = (result.predictions[name].to_numpy() for name in SINGLE_MODELS)
    assert not np.allclose(logistic, boosted)
    np.testing.assert_allclose(result.predictions[BLEND].to_numpy(), (logistic + boosted) / 2)


def test_backtest_predictions_ignore_the_season_they_predict(
    tables: Tables, result: bt.Backtest
) -> None:
    """Rewriting the last season's results must not move its week 1 predictions."""
    later = pl.col("season") == 2024
    changed = tables | {
        "player_games": tables["player_games"].with_columns(
            receptions=pl.when(later)
            .then(15 - pl.col("receptions").clip(0, 15))
            .otherwise("receptions")
        )
    }
    week_1 = (pl.col("season") < 2024) | (pl.col("week") == 1)
    drop = ("receptions", "y_over")
    before = result.predictions.filter(week_1)
    after = bt.run_backtest(rows_from(changed)).predictions.filter(week_1)
    assert not before["receptions"].equals(after["receptions"])
    assert_frame_equal(before.drop(drop), after.drop(drop), check_exact=False, abs_tol=1e-9)


def test_gate_needs_every_baseline_beaten_in_both_scopes() -> None:
    good, bad = {"log_loss": 0.6, "brier": 0.2}, {"log_loss": 0.7, "brier": 0.3}
    scope = {"boosted": good} | dict.fromkeys(bt.REFERENCES, bad)
    assert bt.passes_gate("boosted", {"all": scope, "clean": scope})
    for reference in bt.REFERENCES:
        for measure in ("log_loss", "brier"):
            tied = scope | {reference: bad | {measure: good[measure]}}
            assert not bt.passes_gate("boosted", {"all": scope, "clean": tied})
            assert not bt.passes_gate("boosted", {"all": tied, "clean": scope})


def test_saved_model_predicts_the_same(
    model: TrainedModel, rows: pl.DataFrame, tmp_path: Path
) -> None:
    save_model(model, tmp_path)
    loaded = load_model(tmp_path)
    priced = rows.tail(20).with_columns(line=pl.lit(3.5))
    assert loaded.metadata == model.metadata
    assert loaded.predict(priced).tolist() == model.predict(priced).tolist()
    # Column order in the input does not matter; the manifest decides.
    assert loaded.predict(priced.select(reversed(priced.columns))).tolist() == (
        model.predict(priced).tolist()
    )
    direct = predict_over(model.estimator, add_line_features(priced))
    assert loaded.predict(priced).tolist() == direct.tolist()


def test_saving_switches_models_and_keeps_the_last_one(
    model: TrainedModel, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def named(name: str) -> TrainedModel:
        return TrainedModel(model.estimator, model.columns, {"model": name})

    folders = [save_model(named(name), tmp_path) for name in ("a", "b", "c")]
    assert load_model(tmp_path).metadata == {"model": "c"}
    assert [f.exists() for f in folders] == [False, True, True]

    # A crash before the switch leaves the old model in use, and its leftovers go next time.
    with monkeypatch.context() as patch:
        patch.setattr("os.replace", lambda *_: (_ for _ in ()).throw(OSError("crash")))
        with pytest.raises(OSError, match="crash"):
            save_model(named("d"), tmp_path)
    assert load_model(tmp_path).metadata == {"model": "c"}
    last = save_model(named("e"), tmp_path)
    assert {f.name for f in last.parent.iterdir()} == {folders[2].name, last.name}


def test_v1_model_files_still_load_until_the_next_training(
    model: TrainedModel, tmp_path: Path
) -> None:
    saved = save_model(model, tmp_path / "new")
    flat = tmp_path / "flat"
    flat.mkdir()
    for name in (MODEL_FILE, MANIFEST_FILE, METADATA_FILE):
        shutil.copy(saved / name, flat / name)
    assert load_model(flat).metadata == model.metadata
    folder = save_model(TrainedModel(model.estimator, model.columns, {"model": "v2"}), flat)
    assert model_folder(flat) == folder


def test_mismatched_columns_fail(model: TrainedModel, rows: pl.DataFrame, tmp_path: Path) -> None:
    priced = rows.tail(3).with_columns(line=pl.lit(3.5))
    for column in ("line", "snap_share_l1", "receptions_l10"):
        with pytest.raises(ColumnMismatchError, match=column):
            model.predict(priced.drop(column))
    with pytest.raises(ValueError, match="unpriced"):
        model.predict(priced.with_columns(line=pl.lit(None, pl.Float64)))

    save_model(model, tmp_path)
    swapped = [MODEL_COLUMNS[1], MODEL_COLUMNS[0], *MODEL_COLUMNS[2:]]
    (model_folder(tmp_path) / MANIFEST_FILE).write_text(json.dumps(swapped))
    with pytest.raises(ColumnMismatchError, match="does not belong"):
        load_model(tmp_path)
    save_model(TrainedModel(model.estimator, tuple(swapped), {}), tmp_path)
    with pytest.raises(ColumnMismatchError, match="column order"):
        load_model(tmp_path)


def test_train_command_saves_a_usable_model(
    tables: Tables, rows: pl.DataFrame, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    save(tables, tmp_path)
    models = tmp_path / "models"
    command = ["train", "--data-dir", str(tmp_path), "--model-dir", str(models)]
    assert main(command) == 1  # features have not been built
    run_features(tmp_path)

    # A model that fails the gate is reported but never saved.
    with monkeypatch.context() as patch:
        patch.setattr(bt, "passes_gate", lambda *_: False)
        assert main(command) == 1
    assert (models / LATEST_DIR / REPORT_FILE).exists()
    with pytest.raises(FileNotFoundError):
        model_folder(models)

    monkeypatch.setattr(bt, "passes_gate", lambda *_: True)
    assert main(command) == 0
    model = load_model(models)
    # A later backtest, even a rejected one, leaves the report of the model in use alone.
    report = model_folder(models) / REPORT_FILE
    assert report.read_text("utf-8") == (models / LATEST_DIR / REPORT_FILE).read_text("utf-8")
    (models / LATEST_DIR / REPORT_FILE).write_text("newer")
    assert report.read_text("utf-8") != "newer"
    assert model.metadata["train_seasons"] == [2020, 2021, 2022]
    assert (model.metadata["calibration_season"], model.metadata["target_season"]) == (2023, 2024)
    p = model.predict(rows.tail(5).with_columns(line=pl.lit(2.5)))
    assert ((p > 0) & (p < 1)).all()
    with store.database(tmp_path / store.DB_FILENAME).read() as con:
        runs = con.execute("SELECT status FROM runs WHERE kind = 'train'").fetchall()
        priced = con.execute("SELECT count(*) FROM reception_lines").fetchall()
    assert [r[0] for r in runs] == ["failed", "failed", "success"]
    assert priced == [(0,)]  # synthetic lines are never stored as real ones
