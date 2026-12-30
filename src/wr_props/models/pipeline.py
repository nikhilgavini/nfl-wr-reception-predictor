"""Backtest the candidates, then train and save the one that passes the release gate."""

import json
from importlib.metadata import version
from pathlib import Path

import polars as pl

from wr_props.db import store
from wr_props.models.artifact import TrainedModel, save_model
from wr_props.models.backtest import Backtest, render_report, run_backtest
from wr_props.models.estimators import fit_calibrated, monotonic_violations
from wr_props.models.grid import MODEL_COLUMNS, build_grid, played_rows
from wr_props.models.splits import split_for

REPORT_FILE = "backtest.md"
METRICS_FILE = "backtest.json"


def load_rows(db_path: Path) -> pl.DataFrame:
    """Read every played WR game with its features, receptions and recent history."""
    with store.connect(db_path, read_only=True) as con:
        if not con.sql("SELECT 1 FROM duckdb_tables() WHERE table_name = 'features'").fetchall():
            raise ValueError("no features; run `wr-props features` first")
        features, player_games, games = (
            con.sql(f"SELECT * FROM {table}").pl()
            for table in ("features", "player_games", "games")
        )
    return played_rows(features, player_games, games)


def run_models(data_dir: Path, model_dir: Path, *, train: bool) -> store.RunRecord:
    """Run the backtest and write its report; with ``train``, also save the selected model.

    The saved model predicts the latest season with games and is fitted the way the backtest
    fitted that season. If no model passes the gate, nothing is saved and an error is raised.
    """
    db_path = data_dir / store.DB_FILENAME
    if not db_path.exists():
        raise FileNotFoundError(f"no database at {db_path}; run `wr-props ingest` first")
    run = store.RunRecord("train" if train else "backtest", store.utc_now(), [])
    with store.log_failure(db_path, run):
        rows = load_rows(db_path)
        run.seasons = rows["season"].unique().sort().to_list()
        run.sources = {"models": "features, player_games, games"}
        result = run_backtest(rows)
        write_report(result, model_dir)
        run.row_counts["backtest"] = {
            "games": result.predictions.height,
            "models passed the gate": len(result.passed),
        }
        if train:
            run.row_counts["model"] = _train(rows, result, run, model_dir)
        run.status = "success"
        with store.connect(db_path) as con:
            store.record_run(con, run, store.utc_now())
    return run


def write_report(result: Backtest, model_dir: Path) -> None:
    """Write the backtest as Markdown for people and JSON for the dashboard."""
    model_dir.mkdir(parents=True, exist_ok=True)
    (model_dir / REPORT_FILE).write_text(render_report(result), encoding="utf-8", newline="\n")
    summary = {
        "selected": result.selected,
        "passed": result.passed,
        "monotonic_violations": result.violations,
        "metrics": result.metrics,
        "calibration": result.calibration,
    }
    (model_dir / METRICS_FILE).write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")


def _train(
    rows: pl.DataFrame, result: Backtest, run: store.RunRecord, model_dir: Path
) -> dict[str, int]:
    if result.selected is None:
        raise ValueError(f"no model beat the baselines, so none was saved; see {REPORT_FILE}")
    split = split_for(run.seasons, run.seasons[-1])
    grid = build_grid(rows)
    train = grid.filter(pl.col("season").is_in(split.train))
    calibrate = grid.filter(pl.col("season") == split.calibrate)
    estimator = fit_calibrated(result.selected, train, calibrate)
    if broken := monotonic_violations(estimator, rows):
        raise ValueError(f"P(over) rises with the line in {broken} games, so no model was saved")
    metadata = {
        "model": result.selected,
        "trained_at": run.run_timestamp.isoformat(timespec="seconds") + "Z",
        "train_seasons": list(split.train),
        "calibration_season": split.calibrate,
        "target_season": split.test,
        "training_lines": "synthetic half-points around the average of the last 10 games",
        "backtest": {
            scope: result.metrics[scope][result.selected]
            for scope in ("all", "clean")
            if scope in result.metrics
        },
        "versions": {name: version(name) for name in ("wr-props", "scikit-learn", "numpy")},
    }
    save_model(TrainedModel(estimator, MODEL_COLUMNS, metadata), model_dir)
    return {"training rows": train.height, "calibration rows": calibrate.height}
