# NFL WR Reception Predictor

Will a wide receiver finish over or under a given number of catches this week? This project estimates the probability from public NFL data and shows the history behind it in a dashboard.

> **Status: early development.** You can download the data with `wr-props ingest`, build model inputs with `wr-props features`, train the models with `wr-props train`, and make and grade weekly predictions with `wr-props run`. The dashboard does not exist yet. See [docs/STATUS.md](docs/STATUS.md) for current progress.

## What it will do

- **Pick a receiver** and see their upcoming matchup, recent games and target share.
- **Enter a reception line**, such as 4.5, and get the estimated chance of going over or under it.
- **Stay current** by refreshing data and predictions every day during the season.
- **Keep score** by grading past predictions against actual results.

## How it will work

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

Download every supported season into `data/wr_props.duckdb`. Running it again updates the data without creating duplicates:

```
uv run wr-props ingest --seasons 2016-2026
```

Then build the pre-game features for every past game and each active receiver's next game:

```
uv run wr-props features
```

Then test the models on past seasons and save the best one to `models/`. The report is `models/backtest.md`:

```
uv run wr-props train
```

## Weekly predictions

`run` downloads the current season, updates the features, scores every active receiver's next game and grades finished games. In the off-season it does nothing unless you add `--force`:

```
uv run wr-props run
```

To get probabilities, import lines from a CSV file and score again:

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

Output goes to `logs\run.log`. Every run is also recorded in the `runs` table.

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
| [Status](docs/STATUS.md) | Current progress and next step |
| [Plan](docs/PLAN.md) | Build phases, design decisions and risks |
| [Spec](docs/SPEC.md) | Requirements and acceptance criteria |
| [Features](docs/features.md) | Which model inputs were tested, kept or rejected, and why |
| [Models](docs/models.md) | How the models are trained and how well they do |
| [Tech stack](docs/TECH_STACK.md) | Tools and libraries |
| [AGENTS.md](AGENTS.md) | Instructions for AI coding agents |

## Disclaimer

Predictions are statistical estimates for analysis and learning. They are not financial or betting advice.
