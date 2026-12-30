"""Walk-forward backtest, SPEC metrics, the release gate and the written report."""

from dataclasses import dataclass
from typing import Any

import numpy as np
import polars as pl
from sklearn.metrics import brier_score_loss, log_loss, roc_auc_score

from wr_props.features.builder import KEYS
from wr_props.models.estimators import (
    BASELINES,
    BLEND,
    CANDIDATES,
    SINGLE_MODELS,
    baseline_over,
    calibrated_baseline,
    fit_candidates,
    monotonic_violations,
    predict_over,
)
from wr_props.models.grid import build_grid
from wr_props.models.splits import walk_forward

# Features and settings were chosen on seasons up to this one; later ones are the clean test.
LAST_DEVELOPMENT_SEASON = 2022
HIGH, LOW = 0.58, 0.42
REFERENCES = (*BASELINES, *(f"{name}_calibrated" for name in BASELINES))
CALIBRATION_BINS = 10
# Lines below this are mostly for WRs who rarely play, whom sportsbooks seldom price.
USUAL_LINE = 2.5

Metrics = dict[str, Any]


@dataclass
class Backtest:
    """Headline predictions (one line per game) and everything measured from them."""

    predictions: pl.DataFrame
    metrics: dict[str, dict[str, Metrics]]  # scope -> model -> metrics
    calibration: dict[str, list[Metrics]]  # model -> bins, clean seasons if there are any
    violations: dict[str, int]
    passed: list[str]
    selected: str | None


def score(y: np.ndarray, p: np.ndarray) -> Metrics:
    """Return the SPEC metrics for predictions ``p`` of outcomes ``y``."""
    over, under = p >= HIGH, p <= LOW
    over_picks, over_hits = int(over.sum()), int(y[over].sum())
    confident = over_picks + int(under.sum())
    hits = over_hits + int((1 - y[under]).sum())
    return {
        "games": len(y),
        "roc_auc": float(roc_auc_score(y, p)) if 0 < y.sum() < len(y) else None,
        "log_loss": float(log_loss(y, p, labels=[0, 1])),
        "brier": float(brier_score_loss(y, p, pos_label=1)),
        "confident": confident,
        "confident_hit_rate": hits / confident if confident else None,
        "over_picks": over_picks,
        "over_hit_rate": over_hits / over_picks if over_picks else None,
        "under_rate": 1 - float(y.mean()),  # what always picking the under would hit
    }


def clustered_difference(
    y: np.ndarray, p: np.ndarray, reference: np.ndarray, clusters: np.ndarray
) -> tuple[float, float]:
    """Return the mean log-loss change from ``reference`` and its standard error by game."""

    def losses(q: np.ndarray) -> np.ndarray:
        return -np.log(np.where(y == 1, q, 1 - q))

    diff = losses(p) - losses(reference)
    _, index = np.unique(clusters, return_inverse=True)
    sums = np.bincount(index, weights=diff - diff.mean())
    return float(diff.mean()), float(np.sqrt((sums**2).sum()) / len(diff))


def calibration_curve(y: np.ndarray, p: np.ndarray) -> list[Metrics]:
    """Compare predicted and actual over rates in equal-width probability bins."""
    index = np.minimum((p * CALIBRATION_BINS).astype(int), CALIBRATION_BINS - 1)
    return [
        {
            "from": b / CALIBRATION_BINS,
            "to": (b + 1) / CALIBRATION_BINS,
            "games": int((index == b).sum()),
            "predicted": float(p[index == b].mean()),
            "actual": float(y[index == b].mean()),
        }
        for b in np.unique(index).tolist()
    ]


def _scopes(predictions: pl.DataFrame) -> dict[str, pl.DataFrame]:
    clean = pl.col("season") > LAST_DEVELOPMENT_SEASON
    usual = pl.col("line") >= USUAL_LINE
    scopes = {
        "all": predictions,
        "development": predictions.filter(~clean),
        f"development, line {USUAL_LINE}+": predictions.filter(~clean, usual),
        "clean": predictions.filter(clean),
        f"clean, line {USUAL_LINE}+": predictions.filter(clean, usual),
    }
    for season in predictions["season"].unique().sort().to_list():
        scopes[str(season)] = predictions.filter(pl.col("season") == season)
    return {name: rows for name, rows in scopes.items() if rows.height}


def _measure(rows: pl.DataFrame) -> dict[str, Metrics]:
    y, clusters = rows["y_over"].to_numpy(), rows["game_id"].to_numpy()
    result = {name: score(y, rows[name].to_numpy()) for name in (*CANDIDATES, *REFERENCES)}
    best = min(REFERENCES, key=lambda name: float(result[name]["log_loss"]))
    for name in CANDIDATES:
        change, error = clustered_difference(
            y, rows[name].to_numpy(), rows[best].to_numpy(), clusters
        )
        result[name] |= {"best_reference": best, "vs_best": change, "vs_best_se": error}
    for name in SINGLE_MODELS:
        change, error = clustered_difference(
            y, rows[name].to_numpy(), rows[BLEND].to_numpy(), clusters
        )
        result[name] |= {"vs_blend": change, "vs_blend_se": error}
    return result


def passes_gate(name: str, metrics: dict[str, dict[str, Metrics]]) -> bool:
    """Return whether ``name`` beats every baseline on log loss and Brier score.

    It must do so over all test seasons and again over the clean ones.
    """
    return all(
        metrics[scope][name][measure] < metrics[scope][reference][measure]
        for scope in ("all", "clean")
        if scope in metrics
        for reference in REFERENCES
        for measure in ("log_loss", "brier")
    )


def run_backtest(rows: pl.DataFrame) -> Backtest:
    """Predict each test season from earlier seasons only. ``rows`` come from ``played_rows``."""
    splits = walk_forward(rows["season"].unique().to_list())
    if not splits:
        raise ValueError("the backtest needs at least four seasons of games")
    grid = build_grid(rows)
    violations = dict.fromkeys(CANDIDATES, 0)
    parts = []
    for split in splits:
        train = grid.filter(pl.col("season").is_in(split.train))
        calibrate = grid.filter(pl.col("season") == split.calibrate)
        test = grid.filter(pl.col("season") == split.test, "is_headline")
        predicted = {}
        for name, model in fit_candidates(train, calibrate).items():
            predicted[name] = predict_over(model, test)
            violations[name] += monotonic_violations(model, test)
        for name in BASELINES:
            predicted[name] = baseline_over(name, test)
            predicted[f"{name}_calibrated"] = calibrated_baseline(name, calibrate, test)
        parts.append(
            test.select(*KEYS, "line", "receptions", "y_over").with_columns(
                pl.Series(name, p) for name, p in predicted.items()
            )
        )
    predictions = pl.concat(parts)
    metrics = {scope: _measure(part) for scope, part in _scopes(predictions).items()}
    passed = [n for n in CANDIDATES if passes_gate(n, metrics) and not violations[n]]
    # Choose on development seasons so that the clean ones stay an unbiased test.
    choose_on = metrics.get("development", metrics["all"])
    selected = min(passed, key=lambda n: float(choose_on[n]["log_loss"]), default=None)
    shown = _scopes(predictions).get("clean", predictions)
    curves = {
        name: calibration_curve(shown["y_over"].to_numpy(), shown[name].to_numpy())
        for name in CANDIDATES
    }
    return Backtest(predictions, metrics, curves, violations, passed, selected)


def _table(header: list[str], rows: list[list[str]]) -> list[str]:
    lines = [header, ["---"] * len(header), *rows]
    return ["| " + " | ".join(line) + " |" for line in lines] + [""]


def _number(value: float | None, spec: str) -> str:
    return "n/a" if value is None else format(value, spec)


def render_report(result: Backtest) -> str:
    """Return the backtest as Markdown."""
    seasons = result.predictions["season"].unique().sort().to_list()
    lines = [
        "# Backtest report",
        "",
        f"Walk-forward test on {seasons[0]}-{seasons[-1]}: each season is predicted by a "
        "model trained and calibrated on earlier seasons only. Every WR game counts once, at the "
        "half-point line nearest the WR's average over the last 10 games. These lines are "
        "synthetic, so the results measure probability quality, not an edge over sportsbooks.",
        "",
        f"**Selected model:** {result.selected or 'none, because no model passed the gate'}. "
        f"Passed the release gate: {', '.join(result.passed) or 'none'}.",
        "",
        "Games where P(over) rises with the line: "
        + ", ".join(f"{name} {count}" for name, count in result.violations.items())
        + ".",
        "",
    ]
    for scope, models in result.metrics.items():
        if scope.isdigit():
            continue
        lines += [f"## {scope} ({models[CANDIDATES[0]]['games']} games)", ""]
        header = ["Model", "ROC-AUC", "Log loss", "Brier"]
        header += ["Confident picks", "Hit rate", "Confident overs", "Over hit rate"]
        lines += _table(
            header,
            [
                [
                    name,
                    _number(m["roc_auc"], ".3f"),
                    f"{m['log_loss']:.4f}",
                    f"{m['brier']:.4f}",
                    str(m["confident"]),
                    _number(m["confident_hit_rate"], ".1%"),
                    str(m["over_picks"]),
                    _number(m["over_hit_rate"], ".1%"),
                ]
                for name, m in models.items()
            ],
        )
        under_rate = models[CANDIDATES[0]]["under_rate"]
        lines.append(f"- Always picking the under would hit {under_rate:.1%}.")
        for name in CANDIDATES:
            m = models[name]
            lines.append(
                f"- {name}: log loss {m['vs_best']:+.4f} ± {m['vs_best_se']:.4f} vs. "
                f"{m['best_reference']}, the best baseline here"
            )
        for name in SINGLE_MODELS:
            m = models[name]
            lines.append(
                f"- {name}: log loss {m['vs_blend']:+.4f} ± {m['vs_blend_se']:.4f} vs. {BLEND}"
            )
        lines.append("")
    lines += ["## Log loss by season", ""]
    columns = (*CANDIDATES, *REFERENCES)
    lines += _table(
        ["Season", "Games", *columns],
        [
            [scope, str(m[columns[0]]["games"]), *(f"{m[c]['log_loss']:.4f}" for c in columns)]
            for scope, m in result.metrics.items()
            if scope.isdigit()
        ],
    )
    lines += ["## Calibration, clean seasons when available", ""]
    for name, bins in result.calibration.items():
        lines += [f"### {name}", ""]
        lines += _table(
            ["P(over)", "Games", "Predicted", "Actual"],
            [
                [
                    f"{b['from']:.0%}-{b['to']:.0%}",
                    str(b["games"]),
                    f"{b['predicted']:.1%}",
                    f"{b['actual']:.1%}",
                ]
                for b in bins
            ],
        )
    lines.append(
        f"Confident picks have P(over) of at least {HIGH} or at most {LOW}. "
        "Estimates for analysis only, not betting advice."
    )
    return "\n".join(lines) + "\n"
