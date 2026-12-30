# Models: how they work and how well they do

Two models estimate the chance that a wide receiver (WR) catches more passes than a given line. This page covers how they are trained, tested and chosen. The code is in `src/wr_props/models/`.

## Summary

- **Both models beat every baseline** on log loss and Brier score over 2019-2026, and again over the clean seasons (2023 onward).
- **The saved model is boosted trees.** It had the lower log loss on the development seasons. The two models are nearly tied.
- **On lines of 2.5 and up, logistic regression did better in the clean seasons.** Those are the lines sportsbooks usually offer. Compare the two again in Phase 6 before settling on one.
- **Read the hit rate with care.** Confident picks were right 67.6% of the time in the clean seasons, but always picking the under would have been right 60.4% of the time.
- **Nothing here shows an edge over sportsbooks.** The lines are synthetic, because nflverse has no historical ones.

## Results

Each WR game counts once, at the half-point line nearest the WR's average over the last 10 games. Lower log loss and Brier scores are better. A pick is confident when P(over) is at least 0.58 or at most 0.42.

**Clean seasons, 2023 to 2026 Week 16 (10,694 games)**

| Model | ROC-AUC | Log loss | Brier | Confident picks | Hit rate | Confident overs | Over hit rate |
|---|---|---|---|---|---|---|---|
| Boosted trees | 0.642 | 0.6416 | 0.2252 | 7,342 | 67.6% | 888 | 61.3% |
| Logistic regression | 0.643 | 0.6422 | 0.2253 | 7,353 | 67.6% | 819 | 60.9% |
| Hit rate, last 10 games | 0.560 | 0.6769 | 0.2415 | 7,584 | 60.7% | 1,465 | 45.6% |
| Poisson on the average | 0.577 | 0.6937 | 0.2402 | 5,353 | 65.5% | 255 | 52.5% |
| Hit rate, calibrated | 0.557 | 0.6796 | 0.2417 | 7,194 | 62.7% | 275 | 51.6% |
| Poisson, calibrated | 0.575 | 0.6783 | 0.2381 | 6,141 | 64.9% | 1 | 0.0% |

**Log loss by group of games**

| Games | Boosted | Logistic | Best baseline |
|---|---|---|---|
| All, 2019-2026 (21,288) | 0.6437 | 0.6446 | 0.6780 |
| Development, 2019-2022 (10,594) | 0.6458 | 0.6470 | 0.6776 |
| Development, line 2.5+ (5,865) | 0.6597 | 0.6594 | 0.6758 |
| Clean, 2023-2026 (10,694) | 0.6416 | 0.6422 | 0.6769 |
| Clean, line 2.5+ (5,350) | 0.6542 | 0.6510 | 0.6679 |

Both models also beat every baseline on log loss in each single season. On lines of 2.5 and up the lead is about half as large as it is overall.

**Calibration of the saved model, clean seasons**

| P(over) | Games | Predicted | Actual |
|---|---|---|---|
| 10-20% | 639 | 16.8% | 17.1% |
| 20-30% | 1,720 | 25.7% | 26.6% |
| 30-40% | 3,442 | 35.2% | 34.9% |
| 40-50% | 2,811 | 44.6% | 45.4% |
| 50-60% | 1,396 | 54.2% | 53.9% |
| 60-70% | 617 | 63.7% | 64.5% |
| 70-80% | 69 | 72.7% | 62.3% |

Probabilities match outcomes closely up to 70%. Above that there are few games, and the model looks too confident.

## How it works

- **Lines.** Each past game gets up to seven half-point lines within three catches of the WR's 10-game average, between 0.5 and 10.5. A game's rows total a weight of 1. A WR with no earlier game is treated as averaging 0.7, the average for debuts in 2017-2018. The lines exist only in memory and never enter `reception_lines`.
- **Inputs.** 31 pre-game [features](features.md) and three line features: the line, its gap to the 10-game average, and the log of their ratio.
- **Splits.** To predict a season, a model trains on all seasons up to two years before it and is calibrated on the season in between. The first season tested is 2019.
- **Models.** Logistic regression (gaps filled with the mean and flagged, inputs standardized) and `HistGradientBoostingClassifier` (150 small trees). Both use sigmoid calibration.
- **Falling probabilities.** P(over) must never rise as the line rises. The boosted model is constrained to obey this. Every test game and every training run is checked at all 11 lines, and there were no violations.
- **Baselines.** The share of the last 10 games over the line (with one imaginary over and one under added), and a Poisson model on the 10-game average. Each is also tested after calibration, which makes for a tougher comparison.
- **Release gate.** A model must beat all four baselines on log loss and Brier score, over all test seasons and over the clean ones. Among those that pass, the lowest log loss on the development seasons wins. If none passes, `wr-props train` saves nothing and fails; an older saved model stays in place.

## Choices tested on 2019-2022

These tables show the change in log loss multiplied by 1,000, with its standard error. Positive means worse. Seasons from 2023 onward played no part.

| Change | Boosted | Logistic |
|---|---|---|
| Add the five-game (`_l5`) columns back | +2.6 ± 0.6 | +0.7 ± 0.8 |
| Remove volatility (`_sd`) | -0.1 ± 0.3 | -0.7 ± 0.3 |
| Remove all opponent columns | +0.6 ± 0.4 | +0.1 ± 0.3 |
| Remove catch rate | -0.8 ± 0.3 | -0.7 ± 0.4 |
| Remove last-game snap share | +4.9 ± 1.1 | +3.4 ± 1.1 |
| Remove 10-game averages | +1.4 ± 0.4 | +0.8 ± 0.3 |
| Remove days since last game | +1.5 ± 0.4 | -0.1 ± 0.4 |
| Remove the log-ratio line feature | -0.2 ± 0.5 | +1.3 ± 0.6 |
| Lines within 1 catch of the average, not 3 | +1.1 ± 0.6 | -0.2 ± 0.3 |
| Lines at every half-point | +0.6 ± 0.6 | +0.4 ± 0.3 |

- **The five-game columns are not model inputs.** This was the only planned group that clearly hurt. It departs from the spec's feature list, so the columns stay in the `features` table for the dashboard.
- **Volatility, opponent and catch-rate columns stay.** None passed the three-standard-error rule for removal.
- **Settings matter little.** Different tree sizes, tree counts and regularization moved log loss by about 0.0015 or less in early trials (with the five-game columns still in), apart from very strong regularization, which was worse. Sigmoid calibration was slightly better than isotonic, and keeping 2016 in training helped slightly.

## Known limits

- The tests assume the WR plays, as the features do.
- Past games use final spreads and totals; live predictions use earlier numbers.
- The saved model does not learn from the current season. It is calibrated on last season, exactly as tested. Its inputs do include current-season games.
- Development results are slightly flattering, since choices were made on them. Use the clean ones.

## Files and commands

`wr-props backtest` writes `backtest.md` and `backtest.json` to `models/` in about 20 seconds. `wr-props train` does the same and then saves:

| File | Contents |
|---|---|
| `model.joblib` | The calibrated model |
| `feature_names.json` | Its input columns, in order |
| `metadata.json` | Seasons used, test results and library versions |

Loading fails if the columns differ from the manifest or from the current code. Only load `joblib` files you made yourself, because they can run code.

To repeat the choices table, run `uv run python scripts/ablate_models.py` (about a minute on a 16-thread PC). Later nflverse corrections can shift the numbers slightly.
