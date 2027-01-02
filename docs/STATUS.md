# Project Status

_Last updated: 2027-01-02. Update at the end of every session that changes the repo. Keep the top sections current; add new log entries at the top of the log._

## Now
- **Current phase:** v1 is complete. v2 (FastAPI + React on the Jetson) is planned in [PLAN_V2.md](PLAN_V2.md) on the branch `dev/v2-enhancements`, and not started
- **Next action:** the user reviews PLAN_V2.md and answers its open questions, then phase 1 starts. Keep entering real lines before kickoff so that predictions can be graded
- **Scheduled updates:** on since 2026-12-31, through the Windows task `WR Props Daily` on the dev PC. It runs from this folder

## Phases
See [PLAN.md](PLAN.md) for scope and completion criteria.

- [x] 0. Scaffold
- [x] 1. Ingest + DB
- [x] 2. Features
- [x] 3. Models
- [x] 4. Score + schedule
- [x] 5. Dashboard
- [x] 6. Hardening

## Acceptance criteria (SPEC section 7)
Checked on 2026-12-30.

| Criterion | Evidence |
|---|---|
| Leakage tests pass | `test_target_and_future_stats_never_change_features` and `test_backtest_predictions_ignore_the_season_they_predict` pass, with the other 139 tests |
| Scheduled job works end to end and logs its status | Two forced runs on a copy of the real database: `success` in 11 s each, and the second added no rows. The Windows task started its first run by itself on 2026-12-31 at 08:00 Eastern: `success` |
| Any active WR loads in under 5 s | 46 of the 170 Week 17 WRs, picked at random: 0.67 s at most, and 0.69 s to price a line. The first page after a start took 6.9 s. Measured with Streamlit's test harness, not a browser |

## Open questions and known issues
- The saved model is now the average of boosted trees and logistic regression. The clean seasons had been looked at before it was added, so only games after 2026 Week 16 can confirm it ([models.md](models.md)).
- The models leave out the five-game averages the spec lists, because they made predictions worse. The columns are still in `features`.
- Retrain once a new season has games: a model is fitted for one target season, stored in `metadata.json`.
- Upcoming rows use the weekly roster. In the final Week 16 roster every WR who played was active, but we have not seen how soon before kickoff nflverse lists practice-squad call-ups. A WR listed too late gets no prediction. Until a week's roster is published, the player list is used.
- A WR without a PFR ID (20 of 372 this season) who plays but records no stats is graded `void`, not 0 catches, because snap counts cannot be matched.
- A database created before Phase 2 needs one more `wr-props ingest --seasons 2016-2026` to fill `team_games`.
- WR means the player's *current* primary nflverse position. About 300 past games (1%) where snap counts list the player as WR but nflverse says TE, RB or CB are left out.
- Kickoffs for games not yet scheduled in detail (such as Week 18) are nflverse placeholders until the league sets them. Re-ingesting updates them.
- On the dev PC, Norton scans HTTPS and Anaconda sets `SSL_CERT_FILE` to a bundle without Norton's root, so `uv` downloads fail unless that variable is unset and `--system-certs` is passed. `wr-props ingest` is not affected: it uses the Windows certificate store through `truststore`. Run this in PowerShell before any `uv` command that downloads (add `--system-certs` to `uv add` and `uv lock` too):

  ```powershell
  Remove-Item Env:SSL_CERT_FILE, Env:SSL_CERT_DIR -ErrorAction SilentlyContinue
  uv sync --system-certs
  ```

## Session log

### 2027-01-02: v2 plan
- Added `docs/PLAN_V2.md`. At the user's request it builds on `main` only and does not use the `docs/production-harness` branch, which the user is removing.
- Checked the Jetson over SSH without changing it: Ubuntu 24.04 on ARM, Python 3.12, Docker running, 361 GB free, port 80 free. `uv.lock` has ARM Linux wheels for DuckDB, Polars, NumPy, SciPy and scikit-learn. Nothing was installed or run there.
- Pointed the `WR Props Daily` task back at this folder with `scripts/setup_schedule.ps1`, at the user's request. It had run from `nfl-wr-reception-predictor-prod` since 2027-01-01. The user is deleting that folder.
- Compared both databases first: this one has every line, prediction and grade in the other, plus four newer lines. The models are identical. The first scheduled run from here is due at 11:00 Eastern and has not been checked.
- v2 work happens in this folder on `dev/v2-enhancements`, switching back to `main` after each session. Backed up the database to `data/backups/` and made a test copy in `data/v2-test/`; both match the original.
- No code changed, so `pytest` and `ruff` were not run.

### 2026-12-31: Weekly user guide
- Added `docs/user_guide.md`: the weekly commands, a sample lines CSV and a glossary of accepted weeks, teams and lines. Linked it from the README.
- Checks: imported the sample CSV and scored it on a scratch copy of the real database; all 5 rows were accepted. Reopened the 2025 Super Bowl on the scratch copy: week `22` was accepted and `SB` refused. Only docs changed, so `pytest` and `ruff` were not run.

### 2026-12-31: Worst odds to bet
- Added "Worst odds to bet" to the prediction card: the calibrated probability as break-even American odds, rounded toward the bettor. The tooltip gives both sides. Updated the README and spec.
- Feature formulas and models did not change, so the backtest was not re-run.
- Checked in a browser on a scratch copy of the real database: the card fits at 1280 and 1920 pixels wide; at 1100 some of its labels are cut off.
- Checks: `pytest` (149 passed), `ruff check .`, `ruff format --check .` and `mypy` pass on Python 3.12.

### 2026-12-31: Scheduled updates turned on
- The user merged pull request #4 and registered the `WR Props Daily` task with `scripts/setup_schedule.ps1`.
- Its first run, at 08:00 Eastern, ended in `success`: 169 Week 17 predictions, all `unpriced`, and one removed.
- Only this file changed, so no local checks were run.

### 2026-12-31: Phase 6 complete
- The first CI run on GitHub passed all four jobs, as reported by the user: lint, and tests on Linux (Python 3.11 and 3.12) and Windows (3.12).
- Only this file changed, so no local checks were run.

### 2026-12-30: Phase 6, Hardening
- Added `.github/workflows/ci.yml` (lint, format, types; tests on Linux with Python 3.11 and 3.12 and on Windows with 3.12) and a "Keeping it running" section in the README.
- Compared the models with paired errors and added their average, `blend`, as a candidate. The existing rule selected it. Log loss fell from 0.6458 to 0.6438 on the development seasons and from 0.6416 to 0.6401 on the clean ones, with no regression in any season ([models.md](models.md)).
- Retrained the real model and rescored: 170 Week 17 predictions now come from `blend`, all `unpriced`. Feature formulas did not change.
- Checks: `pytest` (141 passed) on Python 3.12, one process per test file, and on Python 3.11 in a single process from a clean copy of the repo; `ruff check .`, `ruff format --check .` and `mypy` pass on 3.12. All on Windows; Linux was not tested.
- One earlier Python 3.11 run of `tests/test_models.py`, alongside other jobs in a new environment, ended with no output. Its exit code was not recorded. Five later full runs of that file on 3.11 passed, so the cause is unknown.

### 2026-12-30: Phase 5, Dashboard
- Added `app/` (`dashboard.py`, `queries.py`, `charts.py`), `.streamlit/config.toml` (local access only) and `save_manual_line` in `ingest/lines.py`. Start it with `uv run streamlit run app/dashboard.py`.
- Feature formulas and models did not change, so the backtest was not re-run.
- Checked in Chrome on a scratch copy of the real database, in light and dark mode: switching WR took under 1 s, the first page after a server start 8 s, and a real refresh 9 s. Saving a line priced the prediction. The track record was viewed with made-up Week 16 grades. The real database was not written to, so `reception_lines` is still empty.
- Checks: `pytest` (137 passed), `ruff check .`, `ruff format` and `mypy` pass on Python 3.12. CSV upload and line removal were tested only through Streamlit's test harness, not in Chrome.

### 2026-12-30: Daily schedule
- At the user's request, scheduled runs now cover every day of the season instead of Thursday to Monday, so Wednesday games are included. Removed the `--window` option and updated the spec, plan, tech stack and `AGENTS.md`.
- Tasks run every 3 hours from 08:00 to 20:00 Eastern, and hourly on Sunday.
- Checks: an unforced run on a Wednesday succeeded; `pytest` (111 passed), `ruff check .`, `ruff format` and `mypy` pass on Python 3.12. The setup script was only run with `-WhatIf`.

### 2026-12-30: Phase 4, Score + schedule
- Added weekly rosters and injuries to ingest, `wr-props lines` (CSV import), `wr-props score`, `wr-props run`, the `predictions` and `graded_outcomes` tables, and `scripts/setup_schedule.ps1`.
- Upcoming WRs now come from the weekly roster. Feature formulas did not change, so the backtest was not re-run.
- Real data: a run on a Wednesday was a logged no-op. Two forced runs succeeded (18 s and 11 s); the first added 170 Week 17 predictions, all `unpriced`, and the second added none. `reception_lines` is still empty.
- Replayed Week 16 on a scratch copy with made-up lines: 159 WRs priced, 120 frozen at Sunday 14:00 Eastern while 39 updated, then 154 graded and 5 void. All 154 WRs who played had a prediction, grades matched the box scores, and probabilities matched those from full-history features. The replay used the final roster, not the one published before kickoff.
- Checks: `pytest` (110 passed), `ruff check .`, `ruff format` and `mypy` pass on Python 3.12. The setup script was only run with `-WhatIf`; the command it schedules was run by hand.

### 2026-12-30: Phase 3, Models
- Added the synthetic line grid, walk-forward splits, logistic and boosted models with sigmoid calibration, baselines, the release gate, saved models with a column manifest, `wr-props backtest` and `wr-props train`.
- Added a direct `scipy` dependency (already installed through scikit-learn).
- Tested feature groups and line ranges on 2019-2022 (`scripts/ablate_models.py`) and removed the five-game averages from the models. Reasons and full results are in [models.md](models.md).
- Backtest over 2019-2026 (21,288 games): both models beat all baselines. On the clean seasons the saved boosted model has log loss 0.6416 against 0.6769 for the best baseline.
- Checks: two training runs gave identical metrics and identical predictions for the 170 Week 17 rows; P(over) never rose with the line in any test game; `reception_lines` is still empty; `pytest` (59 passed), `ruff check .`, `ruff format --check .` and `mypy` pass on Python 3.12.

### 2026-12-30: Phase 2, Features
- Added `team_games` to ingest, one feature builder for past and upcoming games, the `features` table and `wr-props features`.
- Compared 30 feature groups on 2019-2022 (`scripts/screen_features.py`). Added last-game snap share, 10-game averages and days since last game to the plan; rejected 15 groups. Reasons are in [features.md](features.md).
- Found in real data: nflverse divides air-yards share by passing air yards, and still lists long-gone players as active.
- Built 28,872 rows with 44 features: 28,702 past WR games and 170 for Week 17. A second run gave the same counts.
- Checks: for 8 real weeks from 2016 to 2026, features were identical after deleting that week's and all later results; the screening results were identical on a repeat run; `pytest` (36 passed), `ruff check .`, `ruff format` and `mypy` pass on Python 3.12.

### 2026-12-30: Phase 1, Ingest + DB
- Added the nflverse adapter with schema checks, raw Parquet snapshots, the DuckDB schema and upserts, and a working `wr-props ingest --seasons 2016-2026`.
- Added the `truststore` dependency so downloads work behind antivirus HTTPS scanning.
- Found and handled in real data: missing zero-stat games, special-teams-only rows, and old team codes (`OAK`, `SD`) in schedules and snap counts.
- Backfilled 2016 to 2026 Week 16: 3,033 games, 3,537 WRs, 28,702 WR games. Repeat runs added 0 rows.
- Checks: receptions, targets and yards match nflverse's separate regular-season totals for all 2,665 WR seasons; every player row matches its scheduled game; `pytest` (23 passed), `ruff check .`, `ruff format` and `mypy` pass on Python 3.12.

### 2026-12-30: Phase 0, Scaffold
- Added `pyproject.toml`, `uv.lock`, `.python-version` (3.12), `.gitignore`, the `src/wr_props/` packages and CLI tests.
- `wr-props ingest` and `wr-props run` are stubs that exit 1, so a scheduled job cannot mistake them for success.
- `app/` is not created yet; it arrives in Phase 5.
- Checks: `uv sync --locked` into a new environment, `wr-props --help`, `pytest` (3 passed), `ruff check .`, `ruff format --check .` and `mypy` all pass on Python 3.12. Python 3.11 was not tested.

### 2026-12-30: Planning
- Added `docs/PLAN.md` and `docs/STATUS.md`; linked both from the `AGENTS.md` workflow.
- Decided: synthetic threshold grid for training lines, manual + CSV live lines, local runtime for v1.
- Moved `SPEC.md` and `TECH_STACK.md` into `docs/` and fixed their links in `PLAN.md`.
- Rewrote `README.md` for human readers.
- Checks: relative links in `README.md` and `PLAN.md` resolve. No application code exists yet, so no tests were run.
