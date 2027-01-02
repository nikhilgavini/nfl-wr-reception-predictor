# Project Status

_Last updated: 2027-01-02. Update at the end of every session that changes the repo. Keep the top sections current; add new log entries at the top of the log._

## Now
- **Current phase:** v2 phase 5 (deploy). The container and scripts are ready, and nothing is on the Jetson yet. Phases 1 to 4 are done. All of it is on the branch `dev/v2-enhancements`, and stays there until the phase 6 switch-over. v1 on `main` is still the live version
- **Next action:** push, and check the new `deploy` job in CI. Then install on the Jetson: a read-only deploy key, a copy of the data and models, the password, and a release of the tag `v2.0.0-rc.1`. Then the network checklist and three days of trial. Keep entering real lines before kickoff so that predictions can be graded
- **Scheduled updates:** on since 2026-12-31, through the Windows task `WR Props Daily` on the dev PC. It runs from this folder

## Phases
See [PLAN_V2.md](PLAN_V2.md) for scope and completion criteria. v1 is complete: all its phases and the acceptance criteria in SPEC section 7 were met on 2026-12-31 ([PLAN.md](PLAN.md)).

- [x] 1. Clean up
- [x] 2. Prove the Jetson
- [x] 3. API
- [x] 4. React
- [ ] 5. Deploy
- [ ] 6. Switch over

## Open questions and known issues
- The Jetson cannot read this repo on GitHub: its SSH key is refused. Phase 2 sent the code over SSH instead. `deploy/release.sh` builds from a git tag there, so it needs a read-only deploy key.
- The deploy scripts have run only on the PC (x86, Docker Desktop), not on the Jetson or after a reboot. `copy_backup.ps1` has run only against a stand-in for the Jetson, and its weekly task is not registered.
- The CI job `deploy` has not run yet. It needs GitHub's ARM runners to be available to this repo.
- Building the image on the dev PC fails behind Norton's HTTPS scanning, unless the base images trust its root certificate. The Jetson does not have this problem.
- The browser walkthrough was run by hand, not in CI. The plan wants a few browser tests there; that is still to do in phase 5.
- The pages have been tried in Edge at phone size, not on a real phone.
- `openapi-typescript`, which makes the TypeScript types, is in maintenance mode, and it holds TypeScript at 5.9. It runs only during development.
- The API has not been run on the Jetson, and its memory use there has not been measured.
- Updates now run inside the API process, because DuckDB lets only one process open the file. An update that crashes Python takes the app down until Docker restarts it. It is not retried before the next scheduled time.
- Use `uv sync --inexact` on the dev PC to keep Playwright and pytest-xdist, which are in `.venv` but not in `uv.lock`. A plain `uv sync` or `uv remove` uninstalls them.
- Training has not been run on the Jetson, only features, scoring, grading and updates with the model trained on Windows.
- The saved model is now the average of boosted trees and logistic regression. The clean seasons had been looked at before it was added, so only games after 2026 Week 16 can confirm it ([models.md](models.md)).
- The models leave out the five-game averages the spec lists, because they made predictions worse. The columns are still in `features`.
- Retrain once a new season has games: a model is fitted for one target season, stored in `metadata.json`.
- Upcoming rows use the weekly roster. In the final Week 16 roster every WR who played was active, but we have not seen how soon before kickoff nflverse lists practice-squad call-ups. A WR listed too late gets no prediction. Until a week's roster is published, the player list is used.
- A WR without a PFR ID (20 of 372 this season) who plays but records no stats is graded `void`, not 0 catches, because snap counts cannot be matched.
- WR means the player's *current* primary nflverse position. About 300 past games (1%) where snap counts list the player as WR but nflverse says TE, RB or CB are left out.
- Kickoffs for games not yet scheduled in detail (such as Week 18) are nflverse placeholders until the league sets them. Re-ingesting updates them.
- On the dev PC, Norton scans HTTPS and Anaconda sets `SSL_CERT_FILE` to a bundle without Norton's root, so `uv` downloads fail unless that variable is unset and `--system-certs` is passed. `wr-props ingest` is not affected: it uses the Windows certificate store through `truststore`. Run this in PowerShell before any `uv` command that downloads (add `--system-certs` to `uv add` and `uv lock` too):

  ```powershell
  Remove-Item Env:SSL_CERT_FILE, Env:SSL_CERT_DIR -ErrorAction SilentlyContinue
  uv sync --system-certs
  ```

## Session log
Keep entries short, and drop ones that no longer matter. Full v1 entries are in git: `git show 52dd0ae:docs/STATUS.md`.

### 2027-01-02: v2 phase 5, container and scripts
- The image now contains the web pages. Added `deploy/compose.yaml`, scripts to release, roll back, restore and set the password, and `copy_backup.ps1` for the PC. Updates make a daily backup, and `wr-props backup` copies a database while the app is stopped.
- `tests/deploy.sh` passed with real containers on the PC: a first and a second release, a broken release that went back by itself, rollback both ways, a restore, a damaged backup, and a restore over a damaged database. For that run the image was built beforehand, because of Norton.
- It showed that a stop during the app's first second was ignored for 75 s; fixed with `init: true`.
- A real update on a copy of the data, under the 1 GiB limit, succeeded, used at most 614 MiB and made a 20 MB backup.
- 222 Python tests, `ruff` and `mypy` passed on Windows. `web/` did not change, so its tests were not run again. The new CI job has not run yet.
- The Jetson, the live database and the models were not touched.

### 2027-01-02: v2 phase 4, React
- Added `web/`: sign-in, week list, receiver and track record pages, made for a phone first. `wr-props serve` serves the built files, and CI has a `web` job that also fails if the TypeScript types no longer match the API.
- Looked at every page at 390 and 1280 pixels, in light and dark: nothing scrolls sideways, and the browser reported no errors.
- Went through the parity checklist in Edge at 390 pixels, on a scratch copy of the data: filters, what-if, push chance, save, remove, CSV with a skipped row, a frozen game, a real refresh and signing out. This found that signing out did not show the sign-in page; fixed. `void`, off-season and a partial update do not occur in that data, so only the tests with made-up data cover them.
- 216 Python tests, 13 frontend tests, `ruff`, `mypy`, ESLint and the TypeScript build passed on Windows. CI passed 5 of 5 on draft pull request #6.
- The live database and models were not touched.

### 2027-01-02: v2 phase 3, API
- Added `src/wr_props/api/` with every route in the plan, sign-in, the update job and the schedule, plus `wr-props serve` and `wr-props set-password`. New packages: FastAPI, Uvicorn and Argon2, and `httpx2` for tests. No package already in `uv.lock` changed version.
- 215 tests, `ruff` and `mypy` passed on Windows with Python 3.12. They cover every route signed out, two refreshes at once giving one run, and lines saved by two clients at once. CI passed 4 of 4 on draft pull request #6.
- The real server on a scratch copy of the data did a real update in 5 s. A WR loaded in 0.2 s, a what-if took 0.25 s and a line change about 0.5 s.
- `compare_outputs.py check` still matches v1.0.0 with a gap of 0.
- The live database and models were not touched.

### 2027-01-02: v2 phase 2, prove the Jetson
- Added `deploy/Dockerfile` (Python 3.12, locked packages, not root). It built on the Jetson in 89 s, and the image takes 1.5 GB of disk.
- v2 in the container on the Jetson matched v1.0.0 on Windows, from the same copy of the data: features, picks and grades were identical, and probabilities differed by at most 5.6e-16 (1e-9 is allowed). Made with `compare_outputs.py capture` on each machine, then `compare`.
- Four real updates on a Jetson copy succeeded in 8.1 to 8.5 s each, using at most 560 MiB. The last ran with a 1 GiB memory limit and no swap. The data was already current, so few rows changed.
- 173 tests, `ruff` and `mypy` passed on Windows. The container was not added to CI.
- The live database and models were not touched, and n8n on the Jetson kept running. The image `wr-props:phase2` is still on the Jetson; the test copies were deleted.

### 2027-01-02: v2 phase 1, clean up
- Every item on the cleanup list is done. New: `services/`, `settings.py`, the shared `store.Database` with schema versions, a folder per model, and logging to the console.
- `scripts/compare_outputs.py check` runs v1.0.0 and the current code on copies of one database. Features, picks, probabilities and grades were identical, with a gap of 0. It caught a deliberate error of 2e-9.
- 14 views of the Streamlit page, including saving, removing and uploading lines, were identical to v1. The page also loaded in a browser.
- On scratch copies, `train` gave the same backtest report as v1, and a windowless `run` with a log file succeeded.
- 173 tests, `ruff` and `mypy` passed on Windows with Python 3.12. CI passed 4 of 4 on draft pull request #6: lint, Linux (Python 3.11 and 3.12) and Windows (3.12).
- The live database and models were not touched.
- Decided: v2 stays on its branch until phase 6, so the live task never runs v2 code early. PLAN_V2.md now says so.

### 2027-01-02: v2 plan and setup
- Added [PLAN_V2.md](PLAN_V2.md). It builds on `main` only. Do not use the `docs/production-harness` branch, which the user is removing.
- Pointed the `WR Props Daily` task back at this folder. It had run from `nfl-wr-reception-predictor-prod` since 2027-01-01; this database already had everything in that one, and the user is deleting that folder. The first scheduled run from here, due at 11:00 Eastern, has not been checked.
- Backed up the database to `data/backups/` and made a test copy in `data/v2-test/`. Both match the original.
- Checked the Jetson over SSH without changing it: Ubuntu 24.04 on ARM, Python 3.12, Docker running, 361 GB free, port 80 free. `uv.lock` has ARM Linux wheels for DuckDB, Polars, NumPy, SciPy and scikit-learn. Its access to this repo on GitHub is not confirmed.
- Only docs changed, so `pytest` and `ruff` were not run.

### 2026-12-30 to 2026-12-31: v1 built
Results to compare v2 against:
- **Tests:** 149 passed on 2026-12-31; `ruff` and `mypy` passed. CI passed on Linux (Python 3.11 and 3.12) and Windows (3.12).
- **Model:** `blend`, with log loss 0.6438 on the development seasons and 0.6401 on the clean ones ([models.md](models.md)).
- **Speed on the dev PC:** a full update takes about 11 s. A WR loads in 0.67 s at most and a line is priced in 0.69 s, measured with Streamlit's test harness, not a browser.
- **Unexplained:** one Python 3.11 run of `tests/test_models.py` ended with no output. Five later runs passed.
