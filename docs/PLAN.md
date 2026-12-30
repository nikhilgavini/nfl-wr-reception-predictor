# Build Plan: WR Reception O/U Predictor

How and in what order we build what [SPEC.md](SPEC.md) requires, using [TECH_STACK.md](TECH_STACK.md). Current progress is in [STATUS.md](STATUS.md). Outputs are analytical estimates, not betting advice.

## Decisions
| Topic | v1 choice | Consequence |
|---|---|---|
| Training lines | Synthetic half-point threshold grid | Backtests measure probability quality, not an edge over sportsbooks |
| Live lines | Dashboard entry + CSV | WRs with no line are `unpriced` |
| Runtime | Local, Windows Task Scheduler | Jobs run only while the PC is on; GitHub Actions deferred |
| Storage / UI | DuckDB / Streamlit + Plotly | One codebase |
| Python | `uv`, `>=3.11`, developed on 3.12 | |

## Design rules
**Data**
- Join on the nflverse GSIS `player_id`. Snap counts come from PFR, so map their IDs through `load_players`.
- Player stats omit a WR who played but recorded no stats (about 10% of WR games). Use snap counts to restore those as 0-reception games; otherwise averages skew high. Restore only in games that already have stats, so late box scores never become false zeros.
- A WR is anyone whose primary nflverse position is `WR`. Drop special-teams-only appearances.
- Use current franchise codes (`LV`, `LAC`, `LA`) for all seasons; schedules and snap counts use the code of the time.
- Store kickoffs in UTC and work out the current season in US Eastern time.
- Re-pull the previous week on Thursday to pick up stat corrections.
- Depth charts lose their week column from 2025, so v1 does not depend on them. Participation data is not updated in season, so use snap share as the route proxy.

**Features**
- One feature builder serves both training and live scoring. Every rolling value uses only games before the target game.
- Opponent features aggregate to one row per defense per game before shifting.
- [features.md](features.md) lists every feature kept or rejected, with test results. The models skip the five-game averages ([models.md](models.md)).

**Training grid**
- For each past WR game, create rows at half-point lines around the player's lagged average, within 0.5-10.5. Choose the lines from pre-game data only.
- Rows from one game are correlated: keep them in the same split and weight them to total 1 per game.
- Constrain the boosted model so P(over) never rises as the line rises.
- Candidates are logistic regression, boosted trees and the average of the two. The average is the one in use ([models.md](models.md)).
- Store synthetic lines apart from `reception_lines`, so they can never appear as real ones.

**Evaluation**
- Walk forward by season: train on earlier seasons, calibrate on the next, test on the one after.
- Headline metrics use one line per game (the half-point nearest the lagged average). Pooling the whole grid inflates AUC with easy lines.
- Report ROC-AUC, log loss, Brier score, a calibration curve, and hit rate where `p >= 0.58` or `p <= 0.42`.
- Compare with two baselines: the player's lagged hit rate and a Poisson model on the lagged mean. Test each as is and after the calibration step the models get.

**Predictions**
- Upsert by `(season, week, game_id, player_id)`. Freeze the row at kickoff; only frozen rows are graded.
- What-if lines typed into the dashboard are not saved or graded unless explicitly saved as a line.
- When several lines exist, manual beats CSV, then the newest wins. Whole-number lines that land exactly are graded `push` and excluded from metrics.
- At a whole-number line, P(over) assumes no push; the chance of a push is stored separately.
- A WR with a priced prediction who does not play on offense is graded `void`. Grades are recomputed on every run to pick up stat corrections.
- A WR who leaves the active roster before kickoff loses the prediction. Lines are accepted only before kickoff.

**Schedule**
- Default cadence (Eastern): every day of the season, every 3 hours from 08:00 to 20:00 and hourly on Sunday. The season runs from 7 days before its first game to 3 days after its last. Outside it, log a no-op unless `--force` is passed.
- A run is `success`, `partial` (a source failed, but saved data was scored), `failed` (nothing was scored) or `skipped`. Exit codes: 0 for success and skipped, 2 for partial, 1 for failed.

**Dashboard**
- Confidence tiers use the probability of the pick: Confident from 0.58 (the bucket the backtest reports), Lean from 0.53, else Toss-up.
- Only games that have not kicked off can be priced. Past games show their frozen prediction or none, because the model has seen most past seasons.
- "Refresh now" runs `wr-props run --force` in a separate process. The dashboard cannot tell whether the scheduled task exists; it shows "Out of date" after 24 hours without an update.

**DuckDB**
- A writer locks the file against other processes. Keep connections short, and retry on lock. The dashboard reads read-only and opens a writing connection only to save lines; a lock in `app/queries.py` keeps the two apart, because DuckDB refuses both at once in one process.

## Tables
`games`, `players`, `player_games`, `team_games`, `weekly_rosters`, `injuries`, `reception_lines` (per SPEC, keyed also by `book_or_source`), `features`, `predictions`, `graded_outcomes`, `runs` (timestamp, sources, status, row counts, warnings, error).

`features` is derived, so each `wr-props features` run replaces it.

## Phases
Each phase ends with `pytest` and `ruff check .` passing and STATUS.md updated.

| Phase | Build | Done when |
|---|---|---|
| **0. Scaffold** | `pyproject.toml`, `src/wr_props/` packages, `wr-props` CLI stub, ruff/mypy/pytest config, `.gitignore` (data, models, venv, caches) | Clean `uv sync`; CLI help runs |
| **1. Ingest + DB** | `ingest/` loaders with schema checks and raw Parquet snapshots; `db/` schema and upserts; `wr-props ingest --seasons` | 2016 to current backfilled; second run adds no rows; reception totals match nflverse for sampled players |
| **2. Features** | `features/`: L3/L5/season means and stds, catch rate, target and air-yards share, snap share, rest, home, spread/total, opponent allowed to WRs, team pace | Changing any target-game or future stat leaves its features unchanged; hand-computed fixture matches |
| **3. Models** | `models/`: grid, splits, logistic and boosted pipelines, calibration, backtest report, `joblib` + `feature_names.json` + metadata | Backtest report covers all SPEC metrics and both baselines; mismatched columns fail; P(over) monotonic in line |
| **4. Score + schedule** | CSV line import, scoring, kickoff freeze, grading; `wr-props run [--force]`; Task Scheduler setup script | Forced run works end to end; rerun is idempotent; off-season run is a logged no-op; one failed source is recorded, not hidden |
| **5. Dashboard** | `app/`: sync status and refresh, WR picker, line entry/upload, prediction card (pick, calibrated probability, edge vs. baseline hit rate, confidence tier), game-log chart with line threshold, L5 trend strip, track record | All SPEC section 5 items present; WR loads in under 5 s; `unpriced` state shown; analytical-use disclaimer visible |
| **6. Hardening** | README runbook, CI for tests and lint, model comparison and selection, SPEC section 7 check | Every acceptance criterion demonstrated |

**Later (not v1):** odds API adapter, scheduled runs on GitHub Actions, play-by-play features, FastAPI + React.

## Model release gate
Ship a model only if it beats both baselines on log loss and Brier score across the walk-forward test seasons, and again across the clean ones (2023 onward). `wr-props train` enforces this. If none does, the dashboard uses the better baseline and says so. Feature changes re-run the backtest and report any regression.

## Risks
- **No real-line history:** real-line performance is unknown until enough graded predictions accumulate. Show the sample size next to every hit rate.
- **Season timing:** the 2026 regular season is nearly over, so live grading may be thin until September 2027. Replay past weeks to test the scheduler.
- **`nflreadpy` is beta:** pin through `uv.lock`, isolate it behind `ingest/`, and fail clearly on missing columns.
- **Late scratches:** nflverse injury data refreshes daily. The report has no timestamp of its own, so show when we fetched it. Never infer a status.

## Verified in Phase 1
- Schedules, player stats, snap counts, weekly rosters and injuries all have 2016-2026 files. Earlier seasons were not checked, so ingest starts at 2016.
- Required columns and types are listed in `ingest/nflverse.py`; ingest fails if they change.
- Injuries (`report_status`, `practice_status`) and weekly rosters are loaded only for seasons with games still to play. If either fails, the rest of the run continues.
