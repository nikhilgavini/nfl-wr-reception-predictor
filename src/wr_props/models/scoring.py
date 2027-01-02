"""Score upcoming WR games against the active lines, and grade games that have finished."""

from collections.abc import Callable
from datetime import datetime
from pathlib import Path

import duckdb
import numpy as np
import polars as pl

from wr_props.db import store
from wr_props.features.builder import KEYS
from wr_props.models.artifact import TrainedModel, load_model
from wr_props.models.estimators import baseline_over
from wr_props.models.grid import add_recent_receptions

# Manual lines beat all others, then the newest wins. The source name only breaks ties.
ACTIVE_LINES = """
SELECT game_id, player_id, line, book_or_source, fetched_at AS line_fetched_at
FROM reception_lines
WHERE fetched_at <= ?
QUALIFY row_number() OVER (
    PARTITION BY season, week, game_id, player_id
    ORDER BY book_or_source = 'manual' DESC, fetched_at DESC, book_or_source
) = 1
"""

# Kickoffs come from games, not features, so a rescheduled game is never scored late.
UPCOMING = f"""
SELECT f.* EXCLUDE (kickoff_utc, run_timestamp), g.kickoff_utc,
    l.line, l.book_or_source, l.line_fetched_at,
    r.status AS roster_status,
    i.report_status AS injury_status, i.practice_status, i.run_timestamp AS injuries_fetched_at
FROM features f
JOIN (SELECT game_id, kickoff_utc, home_score FROM games) g USING (game_id)
LEFT JOIN ({ACTIVE_LINES}) l USING (game_id, player_id)
LEFT JOIN weekly_rosters r USING (season, week, team, player_id)
LEFT JOIN injuries i USING (season, week, player_id)
WHERE g.kickoff_utc > ? AND g.home_score IS NULL
ORDER BY g.kickoff_utc, game_id, player_id
"""

# Only predictions made before kickoff count. A WR without a player_games row did not play
# on offense, which voids the pick, but that is only known once snap counts are published.
FINISHED = """
WITH snaps AS (SELECT DISTINCT game_id FROM player_games WHERE offense_snaps IS NOT NULL),
graded AS (
    SELECT p.season, p.week, p.game_id, p.player_id, p.line, p.p_over, p.pick, pg.receptions,
        CASE
            WHEN pg.receptions IS NULL THEN 'void'
            WHEN pg.receptions > p.line THEN 'over'
            WHEN pg.receptions < p.line THEN 'under'
            ELSE 'push'
        END AS result
    FROM predictions p
    JOIN (SELECT game_id, kickoff_utc, home_score FROM games) g USING (game_id)
    LEFT JOIN player_games pg USING (season, week, game_id, player_id)
    WHERE p.status = 'priced' AND g.home_score IS NOT NULL AND p.run_timestamp < g.kickoff_utc
        AND (pg.targets > 0 OR p.game_id IN (SELECT game_id FROM snaps))
)
SELECT *, CASE WHEN result IN ('over', 'under') THEN lower(pick) = result END AS hit
FROM graded
"""

PREDICTION_COLUMNS = (
    *KEYS,
    *("team", "opponent", "kickoff_utc", "status"),
    *("line", "book_or_source", "line_fetched_at"),
    *("p_over", "p_push", "pick", "baseline_p_over"),
    *("roster_status", "injury_status", "practice_status", "injuries_fetched_at"),
)


def price(
    predict: Callable[[pl.DataFrame], np.ndarray], rows: pl.DataFrame
) -> tuple[np.ndarray, np.ndarray]:
    """Return P(over) and P(push) at each row's ``line``.

    ``predict`` is trained on half-points only. At a whole-number line the half-points on
    either side give the chance of landing exactly on it, and P(over) leaves that case out.
    """
    above = predict(rows.with_columns(line=pl.col("line").floor() + 0.5))
    at_least = predict(rows.with_columns(line=pl.col("line").ceil() - 0.5))
    return above / (above + 1 - at_least), at_least - above


def predict_rows(model: TrainedModel, rows: pl.DataFrame) -> pl.DataFrame:
    """Add status, probabilities, pick and baseline. Rows without a line stay ``unpriced``."""
    priced = rows.filter(pl.col("line").is_not_null())
    values = {name: np.empty(0) for name in ("p_over", "p_push", "baseline_p_over")}
    if priced.height:
        values["p_over"], values["p_push"] = price(model.predict, priced)
        values["baseline_p_over"], _ = price(lambda r: baseline_over("hit_rate", r), priced)
    prices = priced.select("game_id", "player_id").with_columns(
        pl.Series(name, p, dtype=pl.Float64) for name, p in values.items()
    )
    is_priced = pl.col("line").is_not_null()
    return rows.join(
        prices, on=["game_id", "player_id"], how="left", maintain_order="left"
    ).with_columns(
        status=pl.when(is_priced).then(pl.lit("priced")).otherwise(pl.lit("unpriced")),
        pick=pl.when(is_priced).then(
            pl.when(pl.col("p_over") > 0.5).then(pl.lit("OVER")).otherwise(pl.lit("UNDER"))
        ),
    )


def run_score(data_dir: Path, model_dir: Path, now: datetime | None = None) -> store.RunRecord:
    """Score every game that has not kicked off, grade finished ones, and log the run.

    A prediction is updated until kickoff and never after it, so that row is what gets graded.
    Grades are recomputed every time to pick up stat corrections.
    """
    db_path = data_dir / store.DB_FILENAME
    if not db_path.exists():
        raise FileNotFoundError(f"no database at {db_path}; run `wr-props ingest` first")
    run = store.RunRecord("score", now or store.utc_now(), [])
    with store.log_failure(db_path, run):
        model = load_model(model_dir)
        with store.database(db_path).write() as con:
            if not store.has_table(con, "features"):
                raise ValueError("no features; run `wr-props features` first")
            # Loading and waiting for the lock take time, so check the clock again here.
            run.run_timestamp = now or store.utc_now()
            with store.transaction(con):
                _score(con, run, model)
                _grade(con, run)
                run.sources = {"model": str(model.metadata["model"]), "lines": "reception_lines"}
                run.status = "success"
                store.record_run(con, run, store.utc_now())
    return run


def _score(con: duckdb.DuckDBPyConnection, run: store.RunRecord, model: TrainedModel) -> None:
    rows = con.sql(UPCOMING, params=[run.run_timestamp, run.run_timestamp]).pl()
    player_games, games = (con.sql(f"SELECT * FROM {t}").pl() for t in ("player_games", "games"))
    rows = add_recent_receptions(rows, player_games, games)
    predictions = (
        predict_rows(model, rows)
        .select(PREDICTION_COLUMNS)
        .with_columns(
            model=pl.lit(str(model.metadata["model"])),
            model_trained_at=pl.lit(str(model.metadata["trained_at"])),
            run_timestamp=pl.lit(run.run_timestamp),
        )
    )
    run.seasons = sorted(set(predictions["season"]))
    target = model.metadata["target_season"]
    if stale := [s for s in run.seasons if s != target]:
        run.warnings.append(
            f"the model was trained for {target}, not {stale}; run `wr-props train`"
        )
    counts = store.upsert(con, "predictions", predictions)
    counts["removed"] = store.remove_withdrawn_predictions(con, predictions, run.run_timestamp)
    counts["priced"] = predictions.filter(pl.col("status") == "priced").height
    run.row_counts["predictions"] = counts


def _grade(con: duckdb.DuckDBPyConnection, run: store.RunRecord) -> None:
    graded = con.sql(FINISHED).pl().with_columns(run_timestamp=pl.lit(run.run_timestamp))
    run.row_counts["graded_outcomes"] = store.upsert(con, "graded_outcomes", graded)
