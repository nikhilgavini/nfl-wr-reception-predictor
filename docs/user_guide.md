# Weekly user guide

What to run each week of the NFL season. Run every command from the project folder. First time here? Do the [setup in the README](../README.md#development-setup) first.

Predictions are statistical estimates, not betting advice.

## Each week

**1. Get the latest data (Tuesday or later).** This grades last week's games and sets up this week's receivers.

```
uv run wr-props run
```

If you turned on the scheduled task, this already happens every day while your PC is on and you are signed in.

**2. Add your lines before kickoff.** Fill in a CSV file ([format below](#lines-csv-file)), then import it and update the predictions:

```
uv run wr-props lines data/my_lines.csv
uv run wr-props score
```

Or skip both commands and use **Upload lines from a CSV file** in the dashboard, which also updates the predictions.

**3. Open the dashboard.**

```
uv run streamlit run app/dashboard.py
```

It opens at `http://localhost:8501`. Press `Ctrl+C` in the terminal to stop it.

**4. Update again on game day (optional).** This picks up roster and injury changes. Close to kickoff is best, because predictions freeze when the game starts.

```
uv run wr-props run
```

## Lines CSV file

Copy this into a text file and save it as `data/my_lines.csv`. **The lines are made up to show the format.** Replace them with real ones, and change the season and week, before you import it.

```csv
season,week,player,line,team,book_or_source
2026,17,Amon-Ra St. Brown,6.5,DET,my-book
2026,17,Marvin Harrison Jr.,4.5,HOU,my-book
2026,17,Jaxon Smith-Njigba,6.5,SEA,my-book
2026,17,Ke'Shawn Williams,2.5,ARI,my-book
2026,17,KJ Osborn,3,TEN,my-book
```

| Column | Required? | What to enter |
|---|---|---|
| `season` | Yes | The year the season started. January 2027 games are season `2026` |
| `week` | Yes | The week number only: `17`, not `Week 17`. Playoff rounds are numbers too: `19` to `22`, not `WC` or `SB` ([list](#weeks)) |
| `player` | Yes | First and last name, such as `Amon-Ra St. Brown` |
| `line` | Yes | A whole or half number from `0.5` to `10.5` |
| `team` | No | Team abbreviation, such as `DET` ([list](#teams)). Needed if two receivers share a name |
| `book_or_source` | No | Where the line came from. Do not use `manual`, which is reserved for the dashboard |

### Player names

- Capital letters, periods, apostrophes, hyphens and accents do not matter: `KJ Osborn` and `K.J. Osborn` both work.
- Endings such as `Jr.`, `Sr.` and `III` are optional.
- Do not shorten first names (`A. St. Brown`) or put the last name first (`St. Brown, Amon-Ra`).
- Nicknames only work if nflverse uses them. If a name is not found, copy it from the dashboard's receiver list.
- Only wide receivers work, not tight ends or running backs.

### If rows are skipped

The import names each skipped row and the reason. The other rows are still saved. Fix the file and import it again: lines from the same source are replaced, not duplicated.

| Message | Fix |
|---|---|
| `no active WR with that name, team and week...` | Check the spelling, team, season and week. The game may also have started |
| `matches several WRs` | Fill in the `team` column |
| `is not a whole or half number` | Use a line such as `4.5` or `5` |

If you use Excel, save the file as **CSV UTF-8 (Comma delimited)**.

## Once a season

After the new season's first games have finished, update the data and retrain the model:

```
uv run wr-props run
uv run wr-props train
```

For errors and backups, see [Keeping it running](../README.md#keeping-it-running).

## Glossary: accepted CSV values

### Weeks

| Games | Enter in `week` |
|---|---|
| Regular season | `1` to `18` |
| Wild Card | `19` |
| Divisional | `20` |
| Conference Championships | `21` |
| Super Bowl | `22` |

- For playoff games, `season` is still the year the season started. The Super Bowl in February 2027 is season `2026`, week `22`.
- Playoff lines can be imported only once the matchup is set and `uv run wr-props run` has downloaded it.

### Teams

| Division | East | North | South | West |
|---|---|---|---|---|
| **AFC** | `BUF` `MIA` `NE` `NYJ` | `BAL` `CIN` `CLE` `PIT` | `HOU` `IND` `JAX` `TEN` | `DEN` `KC` `LAC` `LV` |
| **NFC** | `DAL` `NYG` `PHI` `WAS` | `CHI` `DET` `GB` `MIN` | `ATL` `CAR` `NO` `TB` | `ARI` `LA` `SEA` `SF` |

- `LA` is the Rams and `LAC` is the Chargers. `LAR` also works for the Rams.
- `JAC` also works for Jacksonville, and `WSH` for Washington.
- Full team names, such as `Lions`, do not work.

### Lines

`0.5`, `1`, `1.5`, `2` and so on, up to `10.5`.
