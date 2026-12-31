"""Test on over/under probabilities which feature groups and line ranges matter.

Usage: ``uv run python scripts/ablate_models.py`` after ``wr-props features``.

Changes one group at a time from both models and refits them walk-forward on the development
seasons only (2019-2022). Reproduces the ablation table in docs/models.md. Positive = worse.
"""

import argparse
import os
from concurrent.futures import ProcessPoolExecutor
from functools import cache
from pathlib import Path

os.environ.setdefault("OMP_NUM_THREADS", "2")  # before scikit-learn loads, in every worker
os.environ.setdefault("OPENBLAS_NUM_THREADS", "2")
os.environ.setdefault("POLARS_MAX_THREADS", "2")

import numpy as np  # noqa: E402
import polars as pl  # noqa: E402
from screen_features import SELECTED, names  # noqa: E402

from wr_props.db import store  # noqa: E402
from wr_props.features.builder import FEATURE_COLUMNS  # noqa: E402
from wr_props.models import grid as grid_module  # noqa: E402
from wr_props.models.backtest import LAST_DEVELOPMENT_SEASON, clustered_difference  # noqa: E402
from wr_props.models.estimators import SINGLE_MODELS, fit_calibrated, predict_over  # noqa: E402
from wr_props.models.grid import MODEL_COLUMNS, build_grid  # noqa: E402
from wr_props.models.pipeline import load_rows  # noqa: E402
from wr_props.models.splits import walk_forward  # noqa: E402

ROWS = pl.DataFrame()


def start(rows: pl.DataFrame) -> None:
    global ROWS
    ROWS = rows


@cache
def grid_for(offsets: tuple[int, ...]) -> pl.DataFrame:
    grid_module.OFFSETS = offsets
    return build_grid(ROWS)


def predict(job: tuple[str, list[str], tuple[int, ...]]) -> np.ndarray:
    name, columns, offsets = job
    grid = grid_for(offsets)
    out = []
    for split in walk_forward(ROWS["season"].unique().to_list()):
        model = fit_calibrated(
            name,
            grid.filter(pl.col("season").is_in(split.train)),
            grid.filter(pl.col("season") == split.calibrate),
            columns,
        )
        test = grid.filter(pl.col("season") == split.test, "is_headline")
        out.append(predict_over(model, test, columns))
    return np.concatenate(out)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--data-dir", type=Path, default=Path("data"))
    parser.add_argument("--workers", type=int, default=7)
    args = parser.parse_args()
    rows = load_rows(args.data_dir / store.DB_FILENAME)
    rows = rows.filter(pl.col("season") <= LAST_DEVELOPMENT_SEASON)
    everything, width = list(MODEL_COLUMNS), grid_module.OFFSETS

    def without(columns: list[str]) -> tuple[list[str], tuple[int, ...]]:
        return [c for c in everything if c not in columns], width

    opponent = SELECTED["opponent vs WRs"] + SELECTED["opponent attempts faced"]
    variants = {"reference": (everything, width)}
    variants |= {f"drop {name}": without(columns) for name, columns in SELECTED.items()}
    variants["drop all opponent columns"] = without(opponent)
    variants["drop opponent and sd"] = without(opponent + names("receptions_sd", "targets_sd"))
    variants["add every l5 column"] = (
        everything + [c for c in FEATURE_COLUMNS if c.endswith("_l5")],
        width,
    )
    variants["drop line_log_ratio"] = without(["line_log_ratio"])
    for reach in (1, 2, 10):
        variants[f"lines within {reach} of the average"] = (
            everything,
            tuple(range(-reach, reach + 1)),
        )
    jobs = [(m, columns, offsets) for columns, offsets in variants.values() for m in SINGLE_MODELS]
    with ProcessPoolExecutor(args.workers, initializer=start, initargs=(rows,)) as pool:
        results = list(pool.map(predict, jobs))
    first_test = walk_forward(rows["season"].unique().to_list())[0].test
    test = build_grid(rows).filter(pl.col("season") >= first_test, "is_headline")
    y, clusters = test["y_over"].to_numpy(), test["game_id"].to_numpy()
    print(f"{len(y)} games. Change in log loss x1000 vs. reference (+- standard error)")
    print(f"{'':38}" + "".join(f"{name:>18}" for name in SINGLE_MODELS))
    for i, name in enumerate(variants):
        cells = []
        for k in range(len(SINGLE_MODELS)):
            change, error = clustered_difference(y, results[2 * i + k], results[k], clusters)
            cells.append(f"{1000 * change:+9.2f} +- {1000 * error:4.2f}")
        if i:
            print(f"{name:38}" + "  ".join(cells))


if __name__ == "__main__":
    main()
