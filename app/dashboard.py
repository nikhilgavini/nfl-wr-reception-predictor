"""WR reception over/under dashboard. Start it with ``uv run streamlit run app/dashboard.py``."""

from datetime import datetime
from typing import Literal

import duckdb
import streamlit as st

import charts
from wr_props.db import store
from wr_props.ingest.lines import MAX_LINE, MIN_LINE, parse_line
from wr_props.models.backtest import HIGH
from wr_props.services import actions, estimates, receivers, status, track_record
from wr_props.services import weeks as week_list
from wr_props.services.estimates import Estimate, worst_odds
from wr_props.services.receivers import PastGame, PreGame, Receiver
from wr_props.services.text import american_odds, eastern, matchup, week_name
from wr_props.settings import Settings

SETTINGS = Settings.from_env()
DATA_DIR, MODEL_DIR = SETTINGS.data_dir, SETTINGS.model_dir

DISCLAIMER = "Statistical estimates for analysis. Not financial or betting advice."
BADGES: dict[str, tuple[str, Literal["green", "orange", "red", "gray"]]] = {
    "good": (":material/check_circle:", "green"),
    "warning": (":material/warning:", "orange"),
    "bad": (":material/error:", "red"),
    "idle": (":material/bedtime:", "gray"),
}
SOURCES = {"manual": "entered by hand"}


# ``version`` is the database file's modification time, so a scheduled run clears the cache too.


@st.cache_data(max_entries=4, show_spinner=False)
def weeks(version: int) -> list[week_list.Week]:
    return week_list.load_weeks(DATA_DIR)


@st.cache_data(max_entries=32, show_spinner=False)
def game_log(version: int, player_id: str, before: datetime) -> list[PastGame]:
    return receivers.load_game_log(DATA_DIR, player_id, before)


@st.cache_data(max_entries=32, show_spinner=False)
def pre_game(version: int, game_id: str, player_id: str) -> PreGame | None:
    return receivers.load_pre_game(DATA_DIR, game_id, player_id)


def notify(*messages: actions.Message) -> None:
    """Keep ``messages`` for the next page run."""
    st.session_state.setdefault("messages", []).extend(messages)


# Page sections


def top_bar(version: int, now: datetime) -> tuple[int, int]:
    """Show the week selector and sync status. Returns the chosen season and week."""
    table = weeks(version)
    default = week_list.default_week(table, now)
    season_box, week_box, status_box, button_box = st.columns(
        [1, 1.3, 3, 1.2], vertical_alignment="bottom"
    )
    seasons = sorted({w.season for w in table}, reverse=True)
    season = season_box.selectbox("Season", seasons, index=seasons.index(default.season))
    names = {w.week: week_name(w.week, w.game_type) for w in table if w.season == season}
    options = list(names)
    chosen = default.week if season == default.season else options[-1]
    week = week_box.selectbox(
        "Week", options, index=options.index(chosen), format_func=names.__getitem__
    )

    sync = status.load_sync_status(DATA_DIR, now)
    icon, color = BADGES[sync.level]
    with status_box:
        st.badge(sync.label, icon=icon, color=color, help=sync.detail)
        synced = eastern(sync.last_sync) if sync.last_sync else "never"
        scored = eastern(sync.last_scored) if sync.last_scored else "never"
        st.caption(f"nflverse data: {synced} · Predictions: {scored}")
    if button_box.button("Refresh now", icon=":material/refresh:", width="stretch"):
        with st.spinner("Downloading and scoring. This usually takes under a minute."):
            notify(actions.run_update(DATA_DIR, MODEL_DIR))
        st.rerun()
    if sync.messages:
        with st.expander(f"Details of the last update ({len(sync.messages)})"):
            for message in sync.messages:
                st.text(message)
    return season, week


def pick_wr(board: list[Receiver]) -> Receiver | None:
    """Show the team, slate and WR selectors. Returns the chosen WR."""
    team_box, slate_box, wr_box = st.columns([1, 1.6, 2.6])
    team = team_box.selectbox("Team", ["All teams", *sorted({wr.team for wr in board})])
    if team != "All teams":
        board = [wr for wr in board if wr.team == team]
    kickoffs = sorted({wr.kickoff_utc for wr in board})
    slate = slate_box.selectbox(
        "Kickoff", [None, *kickoffs], format_func=lambda k: eastern(k) if k else "All games"
    )
    if slate:
        board = [wr for wr in board if wr.kickoff_utc == slate]
    rows = {(wr.game_id, wr.player_id): wr for wr in board}
    # Keep the same WR when the week changes, if they have a game in it.
    previous = st.session_state.get("wr")
    if previous and previous not in rows:
        same = [key for key in rows if key[1] == previous[1]]
        st.session_state["wr"] = same[0] if same else next(iter(rows), None)
    chosen = wr_box.selectbox(
        "Wide receiver",
        list(rows),
        key="wr",
        format_func=lambda key: f"{rows[key].name} ({rows[key].team})",
        placeholder="Type a name",
    )
    return rows.get(chosen) if chosen else None


def injury_text(wr: Receiver) -> str:
    """Describe the injury report without ever guessing a status."""
    if wr.report_fetched_at is None:
        return "Injury report: none in our data for this week"
    fetched = f"fetched {eastern(wr.report_fetched_at)}"
    parts = [p for p in (wr.report_status, wr.practice_status) if p]
    return f"Injury report: {', '.join(parts) or 'no status listed'} ({fetched})"


def header(wr: Receiver) -> None:
    st.subheader(f"{wr.name} · {wr.team} {matchup(wr)}")
    facts = [eastern(wr.kickoff_utc)]
    if wr.roster_status:
        facts.append(f"Roster status: {wr.roster_status}")
    st.caption(" · ".join([*facts, injury_text(wr)]))
    if wr.receptions is not None:
        catches = f"{wr.receptions} catch{'' if wr.receptions == 1 else 'es'}"
        graded = f" · graded **{wr.result}**" if wr.result else ""
        st.markdown(f"Final result: **{catches}**{graded}")
    elif wr.result == "void":
        st.markdown("Did not play on offense · graded **void**")


def line_entry(wr: Receiver, is_open: bool) -> float | None:
    """Show the active line and the line input. Returns the line to look at, if any."""
    active = wr.active_line if is_open else wr.predicted_line
    source = wr.active_source if is_open else wr.predicted_source
    if active is None:
        st.markdown("Active line: **none (unpriced)**")
    else:
        st.markdown(f"Active line: **{active:g}** ({SOURCES.get(source or '', source)})")
    # The active line is part of the key, so the input follows it when it changes.
    key = f"{wr.game_id}-{wr.player_id}-{active}-{source}"
    typed = st.number_input(
        "Try a line",
        min_value=MIN_LINE,
        max_value=MAX_LINE,
        value=active,
        step=0.5,
        format="%.1f",
        key=f"line-{key}",
        placeholder="For example 4.5",
        help="Whole or half numbers. Trying a line does not save it.",
    )
    line = None
    if typed is not None:
        try:
            line = parse_line(str(typed))
        except ValueError as exc:
            st.error(f"That {exc}.")
    if is_open:
        save, remove = st.columns(2)
        unchanged = line is None or (line == active and source == "manual")
        if save.button("Save line", disabled=unchanged, width="stretch", key=f"save-{key}"):
            assert line is not None  # the button is disabled without one
            notify(*actions.save_line(DATA_DIR, MODEL_DIR, wr, line).messages)
            st.rerun()
        if source == "manual" and remove.button(
            "Remove line", width="stretch", key=f"remove-{key}"
        ):
            notify(*actions.remove_line(DATA_DIR, MODEL_DIR, wr).messages)
            st.rerun()
        st.caption("A saved line sets the prediction that is graded after the game.")
    return line


def prediction_card(result: Estimate | None, note: str) -> None:
    with st.container(border=True):
        if result is None:
            st.markdown("#### No estimate")
            st.write(note)
            st.caption(DISCLAIMER)
            return
        arrow = charts.MARKERS[result.pick.lower()]
        st.markdown(f"#### {arrow} {result.pick} {result.line:g} receptions")
        probability, odds, edge, tier = st.columns([1.15, 1, 1, 1.25])
        probability.metric(
            "Calibrated probability",
            f"{result.p_pick:.0%}",
            help=f"Over {result.p_over:.0%}, under {1 - result.p_over:.0%}.",
        )
        odds.metric(
            "Worst odds to bet",
            american_odds(worst_odds(result.p_pick)),
            help="The break-even American odds for this pick: at anything worse, the odds imply "
            "a higher probability than the estimate. It is only as good as the estimate. "
            f"Break-even for over: {american_odds(worst_odds(result.p_over))}, "
            f"for under: {american_odds(worst_odds(1 - result.p_over))}.",
        )
        edge.metric(
            "Edge vs. baseline",
            f"{100 * result.edge:+.0f} pts",
            help="The probability minus the baseline: how often this WR landed on that side in "
            "up to 10 previous games, pulled slightly toward 50%. Not an edge over a sportsbook.",
        )
        tier.metric(
            "Confidence",
            result.tier,
            help=f"Confident: {HIGH:.0%} or more. Lean: {estimates.LEAN:.0%} or more. "
            "Toss-up: anything lower.",
        )
        if result.p_push > 0:
            st.write(
                f"Chance of exactly {result.line:g} (push): {result.p_push:.0%}. "
                "The probability above assumes no push."
            )
        st.write(note)
        st.caption(DISCLAIMER)


def rounded(share: float | None) -> float | None:
    """Round to whole percents, because the table would show two decimals."""
    return None if share is None else round(share, 2)


def history(log: list[PastGame], line: float | None, theme: str) -> None:
    st.markdown("#### Game log")
    if not log:
        st.info("No earlier games in the data, which starts in 2016.")
        return
    if line is not None:
        season = log[-1].season
        groups = (
            ("Last 5", log[-5:]),
            ("Last 10", log[-10:]),
            (f"{season} season", [g for g in log if g.season == season]),
        )
        for column, (name, games) in zip(st.columns(3), groups, strict=True):
            overs = sum(g.receptions > line for g in games)
            column.metric(f"Over {line:g}, {name}", f"{overs} of {len(games)}")
    count = st.segmented_control("Games shown", [10, 20, 40], default=10) or 10
    shown = log[-count:]
    st.plotly_chart(
        charts.reception_chart(shown, line, theme),
        theme=None,
        config=charts.CONFIG,
        key="receptions",
        alt="Receptions in each earlier game, compared with the line",
    )
    st.markdown("#### Last five games")
    st.plotly_chart(
        charts.trend_strip(log, theme),
        theme=None,
        config=charts.CONFIG,
        key="trend",
        alt="Targets, catches and share of team targets in the last five games",
    )
    st.caption("Only games before the selected one. Games the WR missed are left out.")
    with st.expander("Games as a table"):
        rows = [
            {
                "Season": g.season,
                "Week": g.week,
                "Opponent": matchup(g),
                "Targets": g.targets,
                "Catches": g.receptions,
                "Yards": g.receiving_yards,
                "Target share": rounded(g.target_share),
                "Snap share": rounded(g.offense_pct),
            }
            | ({f"vs. {line:g}": g.result(line)} if line is not None else {})
            for g in reversed(shown)
        ]
        percent = st.column_config.NumberColumn(format="percent")
        st.dataframe(
            rows,
            hide_index=True,
            column_config={
                "Season": st.column_config.NumberColumn(format="%d"),
                "Target share": percent,
                "Snap share": percent,
            },
        )


FEATURE_ROWS = (
    ("Receptions per game", "receptions", "{:.1f}"),
    ("Targets per game", "targets", "{:.1f}"),
    ("Catch rate", "catch_rate", "{:.0%}"),
    ("Share of team targets", "target_share", "{:.0%}"),
    ("Share of team air yards", "air_yards_share", "{:.0%}"),
    ("Share of snaps", "snap_share", "{:.0%}"),
    ("Opponent: catches allowed to WRs", "opp_wr_receptions", "{:.1f}"),
    ("Opponent: targets allowed to WRs", "opp_wr_targets", "{:.1f}"),
    ("Opponent: passes faced", "opp_pass_attempts", "{:.1f}"),
    ("Team: passes per game", "team_pass_attempts", "{:.1f}"),
)
WINDOWS = {"Last 3": "l3", "Last 5": "l5", "Last 10": "l10", "Season": "season"}


def feature_breakdown(values: PreGame | None) -> None:
    if values is None:
        return
    with st.expander("Pre-game averages behind the estimate"):
        rows = []
        for label, name, fmt in FEATURE_ROWS:
            cells = {w: values.averages[name][key] for w, key in WINDOWS.items()}
            rows.append(
                {"Average": label}
                | {w: "–" if v is None else fmt.format(v) for w, v in cells.items()}
            )
        st.dataframe(rows, hide_index=True)
        facts = []
        if values.team_spread is not None:
            facts.append(f"Team spread: {0 - values.team_spread:+g}")
        if values.total_line is not None:
            facts.append(f"Game total: {values.total_line:g}")
        if values.rest_days is not None:
            facts.append(f"Days of rest: {values.rest_days}")
        st.caption(" · ".join([*facts, "The model does not use the last-5 averages."]))


def graded_picks(season: int) -> None:
    st.markdown(f"#### Graded predictions, {season}")
    graded = track_record.load_track_record(DATA_DIR, season)
    result = track_record.summarize(graded)
    if not graded:
        st.info(
            "Nothing graded yet. Predictions with a saved line are graded once the game is final."
        )
    elif result.games:
        hit, confident, brier, loss = st.columns(4)
        n = result.games
        hit.metric(f"Hit rate ({n} games)", f"{result.hit_rate:.0%}")
        rate = result.confident_hit_rate
        confident.metric(
            f"Confident picks ({result.confident} games)", "–" if rate is None else f"{rate:.0%}"
        )
        brier.metric("Brier score", f"{result.brier:.3f}", help="Lower is better. 50/50: 0.250.")
        loss.metric("Log loss", f"{result.log_loss:.3f}", help="Lower is better. 50/50: 0.693.")
        st.caption(
            f"Always picking the under would have hit {result.under_rate:.0%}. "
            + ("With fewer than 100 games these numbers are mostly luck." if n < 100 else "")
        )
    if graded:
        st.caption(f"Left out of the metrics: {result.pushes} pushes, {result.voids} voids.")
        rows = [
            {
                "Week": g.week,
                "WR": g.name,
                "Game": f"{g.team} vs. {g.opponent}",
                "Line": g.line,
                "Source": g.book_or_source,
                "Pick": g.pick,
                "P(over)": rounded(g.p_over),
                "Catches": g.receptions,
                "Result": g.result,
                "Correct": {True: "yes", False: "no", None: "–"}[g.hit],
            }
            for g in graded
        ]
        percent = st.column_config.NumberColumn(format="percent")
        st.dataframe(rows, hide_index=True, column_config={"P(over)": percent})
    model, problem = estimates.current_model(MODEL_DIR)
    if model is None:
        st.warning(f"No model details: {problem}.")
        return
    past = model.metadata["backtest"].get("clean")
    if past:
        st.markdown("#### Backtest on past seasons")
        st.write(
            f"Over {past['games']:,} WR games since 2023, confident picks were right "
            f"{past['confident_hit_rate']:.1%} of the time. Always picking the under would have "
            f"been right {past['under_rate']:.1%} of the time. The lines were generated from each "
            "WR's average, not taken from sportsbooks, so this says nothing about beating one."
        )


def upload_section() -> None:
    with st.expander("Upload lines from a CSV file"):
        st.write(
            "Required columns: `season`, `week`, `player`, `line`. "
            "Optional: `team`, `player_id`, `book_or_source`. "
            "Lines you enter by hand take priority over uploaded ones."
        )
        with st.form("upload", clear_on_submit=True, border=False):
            file = st.file_uploader("CSV file", type="csv")
            if st.form_submit_button("Import lines"):
                if file is None:
                    st.warning("Choose a file first.")
                else:
                    notify(*actions.import_csv(DATA_DIR, MODEL_DIR, file.getvalue()).messages)
                    st.rerun()


def show() -> None:
    now = store.utc_now()
    version = (DATA_DIR / store.DB_FILENAME).stat().st_mtime_ns
    season, week = top_bar(version, now)
    for message in st.session_state.pop("messages", []):
        getattr(st, message.level)(message.text)
    theme = "dark" if st.context.theme.type == "dark" else "light"
    receiver, record = st.tabs(["Receiver", "Track record"])
    with receiver:
        wr = pick_wr(receivers.load_receivers(DATA_DIR, season, week, now))
        if wr is None:
            st.info("No wide receivers match these filters.")
        else:
            is_open = wr.is_open(now)
            header(wr)
            entry, card = st.columns([1, 2.2], gap="large")
            with entry:
                line = line_entry(wr, is_open)
            with card:
                prediction_card(*estimates.find_estimate(DATA_DIR, MODEL_DIR, wr, line, now))
            history(game_log(version, wr.player_id, wr.kickoff_utc), line, theme)
            feature_breakdown(pre_game(version, wr.game_id, wr.player_id))
        upload_section()
    with record:
        graded_picks(season)


def main() -> None:
    st.set_page_config("WR Reception O/U", page_icon=":material/sports_football:", layout="wide")
    st.title("WR Reception O/U Model")
    st.caption(DISCLAIMER)
    if not (DATA_DIR / store.DB_FILENAME).exists():
        st.error(f"No database in `{DATA_DIR}`. Run `wr-props ingest --seasons 2016-2026` first.")
        return
    try:
        show()
    except duckdb.IOException:
        # A scheduled run holds the file for a few seconds at a time.
        st.warning("The database is being updated. Try again in a few seconds.")
        st.button("Try again")
    except ValueError as exc:
        if "wr-props" not in str(exc):
            raise
        st.error(str(exc))


main()
