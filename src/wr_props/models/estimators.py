"""The scikit-learn candidates, their calibration, and the two baselines."""

import warnings
from collections.abc import Sequence
from typing import TypeAlias

import numpy as np
import polars as pl
from scipy.special import expit, logit, pdtrc
from sklearn.calibration import CalibratedClassifierCV
from sklearn.ensemble import HistGradientBoostingClassifier, VotingClassifier
from sklearn.frozen import FrozenEstimator
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from wr_props.models.grid import (
    LINE_COLUMNS,
    MODEL_COLUMNS,
    full_line_range,
    lagged_average,
    model_matrix,
)

SINGLE_MODELS = ("logistic", "boosted")
# The average of the calibrated single models.
BLEND = "blend"
CANDIDATES = (*SINGLE_MODELS, BLEND)

Fitted: TypeAlias = CalibratedClassifierCV | VotingClassifier
BASELINES = ("hit_rate", "poisson")
# A baseline that claims certainty would get an infinite log loss from a single miss.
BASELINE_RANGE = (0.01, 0.99)


def make_pipeline(name: str, columns: Sequence[str] = MODEL_COLUMNS) -> Pipeline:
    """Return the unfitted pipeline called ``name``. Settings were chosen on 2019-2022."""
    if name == "logistic":
        return Pipeline(
            [
                ("impute", SimpleImputer(add_indicator=True)),
                ("scale", StandardScaler()),
                ("model", LogisticRegression(max_iter=2000)),
            ]
        )
    if name == "boosted":
        # Missing values are handled by the trees. P(over) may only fall as the line rises.
        model = HistGradientBoostingClassifier(
            learning_rate=0.05,
            max_iter=150,
            max_leaf_nodes=8,
            min_samples_leaf=300,
            l2_regularization=10,
            monotonic_cst=[-1 if c in LINE_COLUMNS else 0 for c in columns],
            early_stopping=False,
            random_state=0,
        )
        return Pipeline([("model", model)])
    raise ValueError(f"unknown model {name!r}; choose from {SINGLE_MODELS}")


def fit_calibrated(
    name: str,
    train: pl.DataFrame,
    calibrate: pl.DataFrame,
    columns: Sequence[str] = MODEL_COLUMNS,
) -> CalibratedClassifierCV:
    """Fit on the ``train`` grid, then fit a sigmoid calibration on the ``calibrate`` grid."""
    pipeline = make_pipeline(name, columns)
    pipeline.fit(
        model_matrix(train, columns),
        train["y_over"].to_numpy(),
        model__sample_weight=train["weight"].to_numpy(),
    )
    calibrated = CalibratedClassifierCV(FrozenEstimator(pipeline), method="sigmoid")
    with warnings.catch_warnings():
        # The warning is about refitting without weights. A frozen model is not refitted.
        warnings.filterwarnings("ignore", message="Since FrozenEstimator does not appear")
        calibrated.fit(
            model_matrix(calibrate, columns),
            calibrate["y_over"].to_numpy(),
            sample_weight=calibrate["weight"].to_numpy(),
        )
    return calibrated


def fit_candidates(
    train: pl.DataFrame, calibrate: pl.DataFrame, columns: Sequence[str] = MODEL_COLUMNS
) -> dict[str, Fitted]:
    """Fit every candidate. The blend reuses the fitted single models."""
    fitted: dict[str, Fitted] = {
        name: fit_calibrated(name, train, calibrate, columns) for name in SINGLE_MODELS
    }
    blend = VotingClassifier(
        [(name, FrozenEstimator(model)) for name, model in fitted.items()], voting="soft"
    )
    # The members are frozen, so this only records the two classes.
    blend.fit(model_matrix(calibrate, columns), calibrate["y_over"].to_numpy())
    return fitted | {BLEND: blend}


def predict_over(
    model: Fitted, rows: pl.DataFrame, columns: Sequence[str] = MODEL_COLUMNS
) -> np.ndarray:
    """Return the calibrated P(over) for each row."""
    return np.asarray(model.predict_proba(model_matrix(rows, columns))[:, 1])


def monotonic_violations(model: Fitted, rows: pl.DataFrame) -> int:
    """Count the ``rows`` whose P(over) rises anywhere as the line goes from 0.5 to 10.5."""
    p = predict_over(model, full_line_range(rows)).reshape(rows.height, -1)
    return int((np.diff(p, axis=1) > 1e-9).any(axis=1).sum())


def baseline_over(name: str, rows: pl.DataFrame) -> np.ndarray:
    """Return a baseline's P(over), from the same last 10 games that place the lines."""
    if name == "hit_rate":
        overs = (pl.col("recent") - pl.col("line")).list.eval(pl.element() > 0).list.sum()
        games = pl.col("recent").list.len()
        # One imaginary over and one under keep short histories away from 0% and 100%.
        p = rows.select((overs.fill_null(0) + 1) / (games.fill_null(0) + 2)).to_series().to_numpy()
    elif name == "poisson":
        mean = rows.select(lagged_average()).to_series().to_numpy()
        p = pdtrc(np.floor(rows["line"].to_numpy()), mean)
    else:
        raise ValueError(f"unknown baseline {name!r}; choose from {BASELINES}")
    return np.asarray(np.clip(p, *BASELINE_RANGE))


def calibrated_baseline(name: str, calibrate: pl.DataFrame, test: pl.DataFrame) -> np.ndarray:
    """Return a baseline after the same calibration step the models get: a tougher comparison."""
    x, x_test = (logit(baseline_over(name, rows)) for rows in (calibrate, test))
    fit = LogisticRegression().fit(
        x[:, None], calibrate["y_over"].to_numpy(), sample_weight=calibrate["weight"].to_numpy()
    )
    return np.asarray(expit(fit.intercept_[0] + fit.coef_[0, 0] * x_test))
