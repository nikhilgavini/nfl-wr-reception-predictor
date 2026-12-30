# Features: what we tested, kept and rejected

The `features` table holds 44 numbers about a wide receiver (WR), their team and their opponent before each game. The models use 31 of them. This page explains how they were chosen. The code is in `src/wr_props/features/`.

## Summary

- **Kept from the plan:** averages of receptions, targets, catch rate, target share, air-yards share and snap share; volatility; opponent, team volume and game context.
- **Added to the plan:** snap share in the last game, averages over the last 10 games, and days since the WR last played. Together they improved predictions more than any other change tested.
- **Rejected:** 15 other groups that were tested and did not help, plus several that cannot be known before kickoff.
- **Main lesson:** playing time matters most. Opponent features added nothing measurable once the WR's own usage was known.

## How candidates were tested

`scripts/screen_features.py` predicts each WR's reception count with two simple models, boosted trees and a linear (Poisson) model. It removes one kept group at a time, or adds one rejected group at a time, and measures the change in error.

- **Error measure:** Poisson deviance, where lower is better. The tables show the change multiplied by 1,000, with its standard error (±). For scale, the full set scores 1573 (trees) and 1602 (linear) in the same units.
- **Test seasons:** 2019 to 2022, each predicted from earlier seasons only (10,594 WR games).
- **2023 to 2026 were not used for choosing features**, so the Phase 3 backtest should report those seasons separately as the clean test.
- **Rule for additions:** a clear gain, about three standard errors or more, in at least one model. With this many comparisons, a two-standard-error result can easily be luck.
- **Rule for planned features:** keep them unless they clearly hurt. Phase 3 can remove them after a full backtest.

These tests predict reception counts, not over/under outcomes. Phase 3 repeated them on over/under probabilities; see [models.md](models.md).

## Kept features

Windows: `l1`, `l3`, `l5` and `l10` are the last 1, 3, 5 and 10 games *played*, and can reach into last season. `season` is this season so far. `sd` is standard deviation. The last two columns show how much worse predictions get **without** the group.

| Group | Columns | Why it is here | Trees | Linear |
|---|---|---|---|---|
| Snap share, last game | `snap_share_l1` | Shows a role change or injury before the averages do. **Added to the plan.** | +17.4 ± 3.7 | +12.9 ± 3.5 |
| Last 10 games | `receptions`, `targets`, `target_share`, `snap_share` `_l10` | A steadier estimate of a WR's level than 3 or 5 games. **Added to the plan.** | +16.7 ± 3.5 | +18.7 ± 3.1 |
| Days since last game | `days_since_game` | Long gaps mean injury, benching or a new season. Trees use it; the linear model does not. **Added to the plan.** | +5.4 ± 1.6 | +0.5 ± 1.1 |
| Spread and total | `team_spread`, `total_line` | Expected scoring and game script. A positive spread means the WR's team is favored. | +4.1 ± 1.6 | +1.6 ± 1.5 |
| Team volume | `team_plays`, `team_pass_attempts` `_l5`, `_season` | More plays and passes mean more chances. | +2.9 ± 1.4 | +0.9 ± 0.9 |
| Receptions | `receptions` `_l3`, `_l5`, `_season` | Closest to what is being predicted. Overlaps heavily with targets and snaps. | +2.0 ± 1.7 | 0.0 ± 0.3 |
| Home and rest | `is_home`, `rest_days` | Standard context. Nobody is "home" at a neutral site. | +1.7 ± 0.8 | +0.7 ± 0.9 |
| Targets | `targets` `_l3`, `_l5`, `_season` | Opportunity, less noisy than catches. | +1.6 ± 1.0 | +0.1 ± 0.3 |
| Target share | `target_share` `_l3`, `_l5`, `_season` | Role in the offense, separate from how often the team throws. | +1.3 ± 1.4 | +0.8 ± 0.6 |
| Snap share | `snap_share` `_l3`, `_l5`, `_season` | Stands in for routes run, which nflverse does not update during the season. | +1.3 ± 1.4 | +3.2 ± 1.3 |
| Air-yards share | `air_yards_share` `_l3`, `_l5`, `_season` | Separates deep threats from short-area receivers. | +1.2 ± 0.9 | +1.3 ± 1.0 |
| Catch rate | `catch_rate` `_l3`, `_l5`, `_season` | Turns targets into catches. The linear model needs it; trees do not. | -0.1 ± 1.3 | +12.5 ± 2.1 |
| Volatility | `receptions_sd`, `targets_sd` `_l3`, `_l5`, `_season` | No help predicting the average, but over/under chances also depend on spread. Required by the spec; still inconclusive in Phase 3. | +0.1 ± 1.3 | +0.6 ± 1.4 |
| Opponent vs. WRs | `opp_wr_targets`, `opp_wr_receptions` `_l5`, `_season` | Required by the spec. No measurable gain. | 0.0 ± 1.4 | +0.3 ± 0.8 |
| Opponent pass attempts faced | `opp_pass_attempts` `_l5`, `_season` | Required by the spec. No measurable gain. | -0.4 ± 1.0 | -0.3 ± 0.3 |

A small value does not always mean a group is useless. Receptions, targets, target share and snap share carry much of the same information, so the others cover for whichever one is removed.

Whole sets, for comparison:

| Change | Trees | Linear |
|---|---|---|
| Remove all three groups added to the plan | +39.9 ± 5.3 | +32.2 ± 4.8 |
| Remove every `season` column | +9.3 ± 2.5 | +14.0 ± 3.0 |
| Remove every `l3` column | +2.4 ± 2.0 | +4.3 ± 1.8 |
| Remove every `l5` column | -5.4 ± 2.9 | -1.6 ± 2.9 |
| Use only average receptions over the last 5 games | +103.2 ± 9.2 | +218.6 ± 11.7 |

The five-game window looked redundant here now that `l3`, `l10` and `season` surround it. Phase 3 confirmed that it makes over/under predictions worse, so the models no longer use the `_l5` columns ([models.md](models.md)). They stay in the `features` table for the dashboard.

## Tested and rejected

Here the numbers show the change from **adding** the group. None met the rule for additions.

| Candidate | Why it was considered | Trees | Linear |
|---|---|---|---|
| Last-game targets and receptions | Recent form | +0.6 ± 1.2 | +0.3 ± 0.6 |
| Implied team total | Expected points for the WR's team; calculated from spread and total, which are already included | +0.4 ± 1.1 | 0.0 ± 0.0 |
| Games played this season | How far to trust season averages | +0.1 ± 0.8 | +0.1 ± 0.2 |
| Average target depth (aDOT) | Deep targets are caught less often; catch rate and air-yards share already reflect this | -0.1 ± 1.4 | +0.7 ± 0.9 |
| Receiving yards | Overall production | -1.1 ± 1.4 | +0.1 ± 0.6 |
| Touchdowns, first downs, yards after catch, EPA | Quality of production | -1.0 ± 2.1 | +0.4 ± 1.8 |
| Changed teams since last game | Old usage may not carry over | +0.2 ± 0.5 | +0.4 ± 0.5 |
| Years of experience | Young players improve | +0.8 ± 0.9 | +0.7 ± 0.3 |
| Week number, postseason | Late-season effects | +1.0 ± 1.0 | +0.5 ± 0.4 |
| Team pass rate | Run-heavy or pass-heavy style; team volume covers it | +2.6 ± 1.2 | +0.7 ± 0.5 |
| Team passing quality (EPA, completion rate, yards per attempt) | Better passing, more catches | +2.3 ± 1.1 | +0.2 ± 0.8 |
| Opponent catch rate allowed | Coverage quality | +1.3 ± 1.0 | -0.1 ± 0.3 |
| Opponent plays faced | Opponent pace | +0.6 ± 1.0 | 0.0 ± 0.3 |
| Quarterback changed since last game | A backup can change the passing game | +0.8 ± 0.8 | +0.1 ± 0.1 |
| Dome, division game | Playing conditions, familiarity | -1.1 ± 1.2 | -1.1 ± 0.9 |

## Rejected without testing

| Candidate | Reason |
|---|---|
| Actual temperature and wind | Missing from the schedule for upcoming games, so live predictions could not use them. |
| Final score, game script, overtime | Known only after the game. |
| Injury and practice status, and targets freed up by injured teammates | Likely valuable, but nothing loads injury reports yet. Using who actually played would leak the answer. Revisit once Phase 4 loads them. |
| Depth chart position | nflverse dropped its week column in 2025. |
| Routes run, target rate per route | Participation data is not updated during the season. |
| Red-zone targets and other play-by-play features | Planned for after v1. |
| nflverse `wopr` | A fixed mix of target share and air-yards share, which are both included. |
| Moneyline | Nearly the same information as the spread. |
| Player, team or coach identity | Tends to memorize names, and works poorly for rookies and new hires. |
| Over/under line and its gap to the WR's average | Needed, but it depends on the line, so Phase 3 adds it to the training grid. |

## How the values are calculated

- **Only earlier games count.** Each value comes from the latest game that kicked off strictly before the target game. Past and upcoming games use the same code.
- **Rates are pooled.** Catch rate is total catches divided by total targets, not an average of game percentages. A 10-target game therefore counts more than a 1-target game. Shares work the same way.
- **Air-yards share divides by the team's passing air yards**, matching nflverse. Adding up the receivers' air yards gives a different total in most games since 2019.
- **Unknown means empty, never zero.** A debut has no averages, a season opener has no `season` values, and one game has no standard deviation. The models handle these gaps.
- **Shares follow the player.** After a trade, earlier games still use the team they played for at the time.

## Known limits

- **History starts in 2016**, so veterans look like newcomers early that season. Phase 3 found that training on 2016 still helps slightly.
- **The data covers only games a WR played in.** Predictions therefore assume the WR plays.
- **Spreads and totals for past games are final numbers.** A live prediction made on Thursday uses an earlier number that may still move.
- **"WR" means the player's current position**, as described in [STATUS.md](STATUS.md).

## Reproduce

After `wr-props ingest`, run `uv run python scripts/screen_features.py`. It takes about 35 seconds on a 16-thread PC. Later nflverse corrections can shift the numbers slightly.
