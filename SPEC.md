# SPEC.MD — WR Reception Over/Under Predictor

## 1. Goal
Predict whether an NFL Wide Receiver (WR) will finish **OVER** or **UNDER** a target receptions line (`line`, e.g., `4.5`) for an upcoming game, and expose historical game logs, engineered features, model probabilities, and calibration in an interactive dashboard.

## 2. User Stories
- **WR Selection:** As a user, I can search or pick a WR from a dropdown (filtered by team, slate, or week) and view their upcoming matchup, recent game log, rolling target share, and O/U model output.
- **Custom Line Check:** As a user, I can override or enter a reception line (e.g., `3.5`, `5.5`, `6.5`) to inspect implied Over/Under probabilities and historical hit rate at that threshold.
- **Thu–Mon Freshness:** As a user, I can see when data was last pulled and scored during the Thursday–Monday window, and trigger a manual refresh if needed.
- **Track Record:** As a user, I can view graded past predictions (hit rate, Brier score, log loss) once final box scores land.

## 3. Data & Cadence Requirements
- **Schedule Window:** Automated ingestion/scoring jobs run **Thursday through Monday** during the NFL season (e.g., every 2–4 hours on Thu/Sat/Sun/Mon, plus hourly or pre-kickoff windows on Sunday; no-op outside active weeks unless manually forced).
- **Source Data (`nflreadpy`):**
  - Weekly player receiving stats (targets, receptions, air yards, yards).
  - Schedules/games (`season`, `week`, `game_id`, kickoff time, home/away, spread/total if available).
  - Rosters / depth / position metadata (filter primary `position == "WR"`).
  - Play-by-play (optional v1.1) for target share, ADOT, red-zone targets, and team pass rate.
- **Lines Storage:** Table `reception_lines(season, week, game_id, player_id, line, book_or_source, fetched_at)` supporting manual CSV/UI entry alongside any automated feed.

## 4. Machine Learning Specification
- **Target Variable:** `y_over = 1` if `actual_receptions > line` else `0` (explicitly handle pushes if whole lines are ever entered by excluding or flagging them in training).
- **Baseline Models (`scikit-learn`):**
  1. Logistic Regression (standardized numeric features + `OneHotEncoder` where appropriate).
  2. `HistGradientBoostingClassifier` (or `RandomForestClassifier`).
  3. Probability calibration via `CalibratedClassifierCV` on out-of-fold / validation folds.
- **Core Pre-Game Features (Leak-Free):**
  - Lagged WR rolling means & stds: targets/game, receptions/game, catch rate (`L3`, `L5`, season-to-date).
  - Lagged WR share proxies: team target share, air-yards share.
  - Game context: line value (`line`), implied delta vs. WR lagged receptions average, home/away flag, rest days, Vegas total/spread (if present).
  - Opponent context: lagged opponent pass attempts/receptions/targets allowed to WRs.
- **Validation Strategy:** Expanding-window / season-grouped walk-forward splits (never random K-fold across games in the same season).
- **Primary Metrics:** ROC-AUC, Log Loss, Brier Score, Calibration curve, and hit rate on high-confidence buckets (e.g., `p >= 0.58` or `p <= 0.42`).

## 5. Dashboard (Frontend) Requirements
- **Top Bar:** Season/week selector, last `nflreadpy` sync timestamp, Thu–Mon schedule status badge, manual refresh button.
- **WR Picker:** Searchable WR selector + team filter; shows current team, opponent, kickoff time, and active line.
- **Prediction Card:** Predicted `OVER` / `UNDER`, calibrated probability, edge vs. baseline hit rate, and confidence tier.
- **Visualizations:**
  - Game-by-game receptions bar/line chart with a horizontal dashed threshold at `line` and Over/Under markers.
  - Feature breakdown / recent L5 trend strip (targets, catches, target share).
  - Graded season performance table (predictions vs. actual receptions once completed).

## 6. Non-Goals (v1)
- Real-time in-play/live-betting odds scraping or automated sportsbook execution.
- Multi-sport support or deep neural sequence models before tabular baselines are validated.

## 7. Acceptance Criteria
- `pytest` passes with synthetic leakage tests verifying zero future-game contamination.
- Thu–Mon scheduler executes end-to-end (fetch -> transform -> score -> persist) and logs run status.
- Selecting any active WR in the dashboard renders their game log and O/U prediction in under 5 seconds locally.