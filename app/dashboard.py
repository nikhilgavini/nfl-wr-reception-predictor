"""WR reception over/under dashboard. Start it with ``uv run streamlit run app/dashboard.py``."""

import csv
import os
import subprocess
import sys
import tempfile
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

import duckdb
import polars as pl
import streamlit as st

import charts
import queries
from wr_props.db import store
from wr_props.ingest.lines import MAX_LINE, MIN_LINE, import_lines, parse_line, save_manual_line
from wr_props.models.artifact import MODEL_FILE, ColumnMismatchError, TrainedModel, load_model
from wr_props.models.backtest import HIGH
from wr_props.models.scoring import run_score

DATA_DIR = Path(os.environ.get("WR_PROPS_DATA_DIR", "data"))
MODEL_DIR = Path(os.environ.get("WR_PROPS_MODEL_DIR", "models"))
REFRESH_TIMEOUT = 600  # seconds

DISCLAIMER = "Statistical estimates for analysis and learning. Not financial or betting advice."
BADGES: dict[str, tuple[str, Literal["green", "orange", "red", "gray"]]] = {
    "good": (":material/check_circle:", "green"),
    "warning": (":material/warning:", "orange"),
    "bad": (":material/error:", "red"),
    "idle": (":material/bedtime:", "gray"),
}
SOURCES = {"manual": "entered by hand"}


# ``version`` is the database file's modification time, so a scheduled run clears the cache too.


@st.cache_data(max_entries=4, show_spinner=False)
def weeks(version: int) -> pl.DataFrame:
    return queries.load_weeks(DATA_DIR)


@st.cache_data(max_entries=32, show_spinner=False)
def game_log(version: int, player_id: str, before: datetime) -> pl.DataFrame:
    return queries.load_game_log(DATA_DIR, player_id, before)


@st.cache_data(max_entries=32, show_spinner=False)
def features(version: int, game_id: str, player_id: str) -> dict[str, Any]:
    return queries.load_features(DATA_DIR, game_id, player_id)


@st.cache_resource(max_entries=1, show_spinner=False)
def saved_model(directory: Path, version: int) -> TrainedModel:
    return load_model(directory)


def current_model() -> tuple[TrainedModel | None, str | None]:
    """Return the trained model, or None and the reason there is none."""
    try:
        return saved_model(MODEL_DIR, (MODEL_DIR / MODEL_FILE).stat().st_mtime_ns), None
    except FileNotFoundError:
        return None, "there is no trained model; run `wr-props train`"
    except ColumnMismatchError as exc:
        return None, str(exc)


# Actions. Each leaves a message for the next page run.


def notify(level: str, text: str) -> None:
    st.session_state.setdefault("messages", []).append((level, text))


def refresh() -> None:
    """Run the scheduled job in its own process, so a crash cannot take the page down."""
    command = [sys.executable, "-m", "wr_props.cli", "run", "--force"]
    command += ["--data-dir", str(DATA_DIR), "--model-dir", str(MODEL_DIR)]
    try:
        done = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=os.environ | {"PYTHONIOENCODING": "utf-8"},
            timeout=REFRESH_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        notify("error", f"The update was stopped after {REFRESH_TIMEOUT // 60} minutes.")
        return
    if done.returncode == 0:
        notify("success", "Data and predictions updated.")
    elif done.returncode == 2:
        notify("warning", f"Updated with gaps:\n\n```\n{done.stderr.strip()}\n```")
    else:
        notify("error", f"The update failed:\n\n```\n{done.stderr.strip()}\n```")


def change_lines(job: Callable[[], store.RunRecord], success: str) -> None:
    """Run ``job``, then score again so the saved prediction uses the new lines."""
    with queries.DB_LOCK:
        try:
            run = job()
        except (ValueError, OSError, csv.Error, duckdb.Error) as exc:
            notify("error", f"No line was changed: {exc}")
            return
        for warning in run.warnings:
            notify("warning", warning)
        try:
            for warning in run_score(DATA_DIR, MODEL_DIR).warnings:
                notify("warning", warning)
        except (ValueError, OSError, duckdb.Error) as exc:
            notify("error", f"{success} But predictions could not be updated: {exc}")
            return
    notify("success", success)


def upload(file: Any) -> None:
    """Import an uploaded CSV file and report how many lines it had."""
    counts: dict[str, int] = {}

    def job() -> store.RunRecord:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "upload.csv"
            path.write_bytes(file.getvalue())
            run = import_lines(DATA_DIR, path)
        counts.update(run.row_counts["reception_lines"])
        return run

    change_lines(job, "The file was read and predictions were updated.")
    if counts:
        notify("info", f"{counts['received']} lines saved, {counts['skipped']} rows skipped.")


# Page sections


def top_bar(version: int, now: datetime) -> tuple[int, int]:
    """Show the week selector and sync status. Returns the chosen season and week."""
    table = weeks(version)
    default_season, default_week = queries.default_week(table, now)
    season_box, week_box, status_box, button_box = st.columns(
        [1, 1.3, 3, 1.2], vertical_alignment="bottom"
    )
    seasons = table["season"].unique().sort(descending=True).to_list()
    season = season_box.selectbox("Season", seasons, index=seasons.index(default_season))
    rounds = table.filter(pl.col("season") == season)
    names = {r["week"]: queries.week_name(r["week"], r["game_type"]) for r in rounds.to_dicts()}
    options = list(names)
    chosen = default_week if season == default_season else options[-1]
    week = week_box.selectbox(
        "Week", options, index=options.index(chosen), format_func=names.__getitem__
    )

    status = queries.load_sync_status(DATA_DIR, now)
    icon, color = BADGES[status.level]
    with status_box:
        st.badge(status.label, icon=icon, color=color, help=status.detail)
        synced = queries.eastern(status.last_sync) if status.last_sync else "never"
        scored = queries.eastern(status.last_scored) if status.last_scored else "never"
        st.caption(f"nflverse data: {synced} · Predictions: {scored}")
    if button_box.button("Refresh now", icon=":material/refresh:", width="stretch"):
        with st.spinner("Downloading and scoring. This usually takes under a minute."):
            refresh()
        st.rerun()
    if status.messages:
        with st.expander(f"Details of the last update ({len(status.messages)})"):
            for message in status.messages:
                st.text(message)
    return season, week


def pick_wr(board: pl.DataFrame) -> dict[str, Any] | None:
    """Show the team, slate and WR selectors. Returns the chosen board row."""
    team_box, slate_box, wr_box = st.columns([1, 1.6, 2.6])
    team = team_box.selectbox("Team", ["All teams", *board["team"].unique().sort()])
    if team != "All teams":
        board = board.filter(pl.col("team") == team)
    kickoffs = board["kickoff_utc"].unique().sort().to_list()
    slate = slate_box.selectbox(
        "Kickoff", [None, *kickoffs], format_func=lambda k: queries.eastern(k) if k else "All games"
    )
    if slate:
        board = board.filter(pl.col("kickoff_utc") == slate)
    rows = {(r["game_id"], r["player_id"]): r for r in board.to_dicts()}
    # Keep the same WR when the week changes, if they have a game in it.
    previous = st.session_state.get("wr")
    if previous and previous not in rows:
        same = [key for key in rows if key[1] == previous[1]]
        st.session_state["wr"] = same[0] if same else next(iter(rows), None)
    chosen = wr_box.selectbox(
        "Wide receiver",
        list(rows),
        key="wr",
        format_func=lambda key: f"{rows[key]['name']} ({rows[key]['team']})",
        placeholder="Type a name",
    )
    return rows.get(chosen) if chosen else None


def injury_text(wr: dict[str, Any]) -> str:
    """Describe the injury report without ever guessing a status."""
    if wr["report_fetched_at"] is None:
        return "Injury report: none in our data for this week"
    fetched = f"fetched {queries.eastern(wr['report_fetched_at'])}"
    parts = [p for p in (wr["report_status"], wr["practice_status"]) if p]
    return f"Injury report: {', '.join(parts) or 'no status listed'} ({fetched})"


def header(wr: dict[str, Any]) -> None:
    st.subheader(f"{wr['name']} · {wr['team']} {queries.matchup(wr)}")
    facts = [queries.eastern(wr["kickoff_utc"])]
    if wr["roster_status"]:
        facts.append(f"Roster status: {wr['roster_status']}")
    st.caption(" · ".join([*facts, injury_text(wr)]))
    if wr["receptions"] is not None:
        catches = f"{wr['receptions']} catch{'' if wr['receptions'] == 1 else 'es'}"
        graded = f" · graded **{wr['result']}**" if wr["result"] else ""
        st.markdown(f"Final result: **{catches}**{graded}")
    elif wr["result"] == "void":
        st.markdown("Did not play on offense · graded **void**")


def line_entry(wr: dict[str, Any], is_open: bool) -> float | None:
    """Show the active line and the line input. Returns the line to look at, if any."""
    active = wr["active_line"] if is_open else wr["predicted_line"]
    source = wr["active_source"] if is_open else wr["predicted_source"]
    if active is None:
        st.markdown("Active line: **none (unpriced)**")
    else:
        st.markdown(f"Active line: **{active:g}** ({SOURCES.get(source, source)})")
    # The active line is part of the key, so the input follows it when it changes.
    key = f"{wr['game_id']}-{wr['player_id']}-{active}-{source}"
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
            change_lines(
                lambda: save_manual_line(DATA_DIR, wr["game_id"], wr["player_id"], line),
                f"Saved {line:g} for {wr['name']}.",
            )
            st.rerun()
        if source == "manual" and remove.button(
            "Remove line", width="stretch", key=f"remove-{key}"
        ):
            change_lines(
                lambda: save_manual_line(DATA_DIR, wr["game_id"], wr["player_id"], None),
                f"Removed your line for {wr['name']}.",
            )
            st.rerun()
        st.caption("A saved line sets the prediction that is graded after the game.")
    return line


def find_estimate(
    wr: dict[str, Any], line: float | None, is_open: bool, now: datetime
) -> tuple[queries.Estimate | None, str]:
    """Return the estimate at ``line`` and a sentence on where it comes from or why not."""
    saved = queries.saved_estimate(wr)
    if line is None:
        if wr["status"] is None and not is_open:
            return None, "No prediction was made for this game."
        if not is_open:
            return None, "Unpriced: no line was saved before kickoff."
        return None, "Unpriced: enter a line to see an estimate."
    if saved and saved.line == line and (is_open is False or wr["active_line"] == line):
        when = f"Saved prediction from {queries.eastern(wr['predicted_at'])}."
        return saved, when if is_open else f"{when} Frozen at kickoff."
    if not is_open:
        if saved:
            return None, f"The prediction froze at kickoff with a line of {saved.line:g}."
        return None, "This game was not priced before kickoff, so there is no estimate."
    model, problem = current_model()
    row = queries.load_open_row(DATA_DIR, wr["game_id"], wr["player_id"], now)
    if row.is_empty():
        return None, "This game can no longer be priced."
    note = "What-if estimate. It is not saved."
    if wr["active_line"] == line:
        note = "This line has not been scored yet. The next update will save the prediction."
    if problem:
        note += f" It shows the baseline hit rate, not a model, because {problem}."
    return queries.estimate(model, row, line), note


def prediction_card(result: queries.Estimate | None, note: str) -> None:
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
            queries.worst_odds(result.p_pick),
            help="The break-even American odds for this pick: at anything worse, the odds imply "
            "a higher probability than the estimate. It is only as good as the estimate. "
            f"Break-even for over: {queries.worst_odds(result.p_over)}, "
            f"for under: {queries.worst_odds(1 - result.p_over)}.",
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
            help=f"Confident: {HIGH:.0%} or more. Lean: {queries.LEAN:.0%} or more. "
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


def history(log: pl.DataFrame, line: float | None, theme: str) -> None:
    st.markdown("#### Game log")
    if log.is_empty():
        st.info("No earlier games in the data, which starts in 2016.")
        return
    if line is not None:
        season = log["season"][-1]
        groups = (
            ("Last 5", log.tail(5)),
            ("Last 10", log.tail(10)),
            (f"{season} season", log.filter(pl.col("season") == season)),
        )
        for column, (name, games) in zip(st.columns(3), groups, strict=True):
            overs = games.filter(pl.col("receptions") > line).height
            column.metric(f"Over {line:g}, {name}", f"{overs} of {games.height}")
    count = st.segmented_control("Games shown", [10, 20, 40], default=10) or 10
    shown = log.tail(count)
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
        table = queries.with_results(shown, line) if line is not None else shown
        rows = [
            {
                "Season": g["season"],
                "Week": g["week"],
                "Opponent": queries.matchup(g),
                "Targets": g["targets"],
                "Catches": g["receptions"],
                "Yards": g["receiving_yards"],
                "Target share": rounded(g["target_share"]),
                "Snap share": rounded(g["offense_pct"]),
            }
            | ({f"vs. {line:g}": g["result"]} if line is not None else {})
            for g in reversed(table.to_dicts())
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


def feature_breakdown(values: dict[str, Any]) -> None:
    if not values:
        return
    with st.expander("Pre-game averages behind the estimate"):
        rows = []
        for label, name, fmt in FEATURE_ROWS:
            cells = {w: values.get(f"{name}_{suffix}") for w, suffix in WINDOWS.items()}
            rows.append(
                {"Average": label}
                | {w: "–" if v is None else fmt.format(v) for w, v in cells.items()}
            )
        st.dataframe(rows, hide_index=True)
        facts = []
        if values["team_spread"] is not None:
            facts.append(f"Team spread: {0 - values['team_spread']:+g}")
        if values["total_line"] is not None:
            facts.append(f"Game total: {values['total_line']:g}")
        if values["rest_days"] is not None:
            facts.append(f"Days of rest: {values['rest_days']}")
        st.caption(" · ".join([*facts, "The model does not use the last-5 averages."]))


def track_record(season: int) -> None:
    st.markdown(f"#### Graded predictions, {season}")
    graded = queries.load_track_record(DATA_DIR, season)
    result = queries.summarize(graded)
    if graded.is_empty():
        st.info(
            "Nothing graded yet. Predictions with a saved line are graded once the game is final."
        )
    elif result["games"]:
        hit, confident, brier, loss = st.columns(4)
        n = result["games"]
        hit.metric(f"Hit rate ({n} games)", f"{result['hit_rate']:.0%}")
        rate = result["confident_hit_rate"]
        confident.metric(
            f"Confident picks ({result['confident']} games)", "–" if rate is None else f"{rate:.0%}"
        )
        brier.metric("Brier score", f"{result['brier']:.3f}", help="Lower is better. 50/50: 0.250.")
        loss.metric("Log loss", f"{result['log_loss']:.3f}", help="Lower is better. 50/50: 0.693.")
        st.caption(
            f"Always picking the under would have hit {result['under_rate']:.0%}. "
            + ("With fewer than 100 games these numbers are mostly luck." if n < 100 else "")
        )
    if not graded.is_empty():
        st.caption(f"Left out of the metrics: {result['push']} pushes, {result['void']} voids.")
        rows = [
            {
                "Week": g["week"],
                "WR": g["name"],
                "Game": f"{g['team']} vs. {g['opponent']}",
                "Line": g["line"],
                "Source": g["book_or_source"],
                "Pick": g["pick"],
                "P(over)": rounded(g["p_over"]),
                "Catches": g["receptions"],
                "Result": g["result"],
                "Correct": {True: "yes", False: "no", None: "–"}[g["hit"]],
            }
            for g in graded.to_dicts()
        ]
        percent = st.column_config.NumberColumn(format="percent")
        st.dataframe(rows, hide_index=True, column_config={"P(over)": percent})
    model, problem = current_model()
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
                    upload(file)
                    st.rerun()


def show() -> None:
    now = store.utc_now()
    version = (DATA_DIR / store.DB_FILENAME).stat().st_mtime_ns
    season, week = top_bar(version, now)
    for level, text in st.session_state.pop("messages", []):
        getattr(st, level)(text)
    theme = "dark" if st.context.theme.type == "dark" else "light"
    receiver, record = st.tabs(["Receiver", "Track record"])
    with receiver:
        wr = pick_wr(queries.load_board(DATA_DIR, season, week, now))
        if wr is None:
            st.info("No wide receivers match these filters.")
        else:
            is_open = wr["kickoff_utc"] > now and not wr["final"]
            header(wr)
            entry, card = st.columns([1, 2.2], gap="large")
            with entry:
                line = line_entry(wr, is_open)
            with card:
                prediction_card(*find_estimate(wr, line, is_open, now))
            history(game_log(version, wr["player_id"], wr["kickoff_utc"]), line, theme)
            feature_breakdown(features(version, wr["game_id"], wr["player_id"]))
        upload_section()
    with record:
        track_record(season)


def main() -> None:
    st.set_page_config("WR Reception O/U", page_icon=":material/sports_football:", layout="wide")
    st.title("WR receptions: over or under?")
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
