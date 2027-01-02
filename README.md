# NFL WR Reception Predictor

Will a wide receiver finish over or under a given number of catches this week? This project estimates the probability from public NFL data and shows the history behind it in a dashboard.

> **Status: version 1 is built.** The full pipeline and the dashboard work on your own computer. It has not been graded against real lines yet. See [docs/STATUS.md](docs/STATUS.md) for current progress.

## What it does

- **Pick a receiver** and see their upcoming matchup, recent games and target share.
- **Enter a reception line**, such as 4.5, and get the estimated chance of going over or under it.
- **Stay current** by refreshing data and predictions every day during the season.
- **Keep score** by grading past predictions against actual results.

## How it works

1. Download player stats, schedules and rosters from [nflverse](https://github.com/nflverse) using `nflreadpy`.
2. Summarize each receiver's recent form, role in the offense and opponent, using only information available before kickoff.
3. Estimate over/under probabilities with scikit-learn models, tested on seasons they were not trained on.
4. Store the results in a local DuckDB database and show them in a Streamlit dashboard.

## Development setup

Requires [`uv`](https://docs.astral.sh/uv/).

```
uv sync
uv run wr-props --help
uv run pytest
uv run ruff check .
uv run mypy
```

GitHub Actions runs the same checks on every pull request and every push to `main`, on Python 3.11 and 3.12.

Download every supported season into `data/wr_props.duckdb`. Running it again updates the data without creating duplicates:

```
uv run wr-props ingest --seasons 2016-2026
```

Then build the pre-game features for every past game and each active receiver's next game:

```
uv run wr-props features
```

Then test the models on past seasons and save the best one to `models/`. The report is `models/latest_backtest/backtest.md`:

```
uv run wr-props train
```

## Dashboard

Download the data, build the features and train a model first (see above). Then, from the project folder:

```
uv run streamlit run app/dashboard.py
```

It opens at `http://localhost:8501` and can only be reached from your own computer.

- **Receiver** shows the matchup, the estimate and recent games. Pick a season and week, then filter by team or kickoff.
- **Try a line** to get an estimate without saving anything. **Save line** makes it the one that is graded after the game. Saved lines take priority over imported ones and lock at kickoff.
- **Confidence** is "Confident" from 58%, "Lean" from 53% and "Toss-up" below that.
- **Worst odds to bet** turns the probability into break-even American odds, such as -150 for 60%. Worse odds than that imply a higher probability than the estimate.
- **Edge vs. baseline** compares the estimate with the receiver's own recent hit rate, not with a sportsbook.
- **Refresh now** does the same as `wr-props run --force`.
- **Track record** lists graded predictions with their hit rate, Brier score and log loss.

<img width="1548" height="1040" alt="image" src="https://github.com/user-attachments/assets/8b1b5f35-2b43-402f-bd20-e26636c86f8b" />
<img width="1535" height="1252" alt="image" src="https://github.com/user-attachments/assets/b3a9dec3-ba58-472f-a9a2-6ebafe0dca39" />

## Weekly predictions

`run` downloads the current season, updates the features, scores every active receiver's next game and grades finished games. In the off-season it does nothing unless you add `--force`:

```
uv run wr-props run
```

To get probabilities, enter lines in the dashboard, or import them from a CSV file and score again:

```
uv run wr-props lines my_lines.csv
uv run wr-props score
```

```csv
season,week,player,line,team,book_or_source
2026,17,Example Player,4.5,DET,my-book
```

- `season`, `week`, `player` and `line` are required. `team`, `player_id` and `book_or_source` are optional.
- Lines must be whole or half numbers from 0.5 to 10.5, for games that have not started.
- Rows that cannot be used are skipped and listed. The other rows are still imported.
- A prediction can change until kickoff. After that it is frozen and later graded.

To run it on a schedule (Windows, PowerShell), preview the task with `-WhatIf`, then run the script without it. `-Remove` deletes the task:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup_schedule.ps1 -WhatIf
```

Output goes to `logs\run.log`, with the time of each line. Every run is also recorded in the `runs` table.

## Keeping it running

| When | Do this |
|---|---|
| Something looks wrong | Read the status at the top of the dashboard, then the end of `logs\run.log` |
| The status says "Out of date" | Check that the PC was on and the scheduled task exists, or press **Refresh now** |
| A run is `partial` | A download failed and older data was scored. The next run tries again |
| A run is `failed` | Nothing was scored. Fix the error it shows, then run `uv run wr-props run --force` |
| A new season has its first finished games | Run `uv run wr-props train`. A warning says the model was trained for another season until you do |
| The code's model inputs changed | Run `uv run wr-props features`, then `uv run wr-props train` |

`wr-props run` exits with 0 for success or nothing to do, 2 for partial and 1 for failed.

**Back up `data/wr_props.duckdb`.** Your lines, predictions and grades exist only there. Everything else can be downloaded or rebuilt. Copy the file while no update is running.

## If downloads fail

If `uv sync` fails with `invalid peer certificate: UnknownIssuer`, antivirus software or a proxy is probably scanning HTTPS traffic. Use the Windows certificate store instead (PowerShell):

```powershell
Remove-Item Env:SSL_CERT_FILE, Env:SSL_CERT_DIR -ErrorAction SilentlyContinue
uv sync --system-certs
```

## Good to know

- **Lines are entered by hand or uploaded as a CSV.** The first version has no sportsbook feed. A receiver without a line is marked "unpriced".
- **The model trains on generated lines**, because nflverse does not provide historical sportsbook lines. Test results will show how reliable the probabilities are, not whether they beat a sportsbook.
- **The first version runs on your own computer**, so scheduled updates happen only while it is on.

## Project docs

| Document | What it covers |
|---|---|
| [User guide](docs/user_guide.md) | Commands to run each week and the lines CSV format |
| [Status](docs/STATUS.md) | Current progress and next step |
| [Plan](docs/PLAN.md) | Build phases, design decisions and risks |
| [Spec](docs/SPEC.md) | Requirements and acceptance criteria |
| [Features](docs/features.md) | Which model inputs were tested, kept or rejected, and why |
| [Models](docs/models.md) | How the models are trained and how well they do |
| [Tech stack](docs/TECH_STACK.md) | Tools and libraries |
| [AGENTS.md](AGENTS.md) | Instructions for AI coding agents |

## Disclaimer

Predictions are statistical estimates for analysis and learning. They are not financial or betting advice.
