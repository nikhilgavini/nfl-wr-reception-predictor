"""Plotly charts. Colors were checked for color blindness and contrast in both themes."""

from collections.abc import Sequence

import plotly.graph_objects as go
from plotly.subplots import make_subplots

from wr_props.services.receivers import PastGame
from wr_props.services.text import matchup

PALETTES = {
    "light": {
        "over": "#257de0",
        "under": "#f47230",
        "push": "#9c9c9c",
        "ink": "#191919",
        "muted": "#666666",
        "grid": "#e7e7e7",
        "surface": "#ffffff",
    },
    "dark": {
        "over": "#338ced",
        "under": "#e76624",
        "push": "#7a7a7a",
        "ink": "#efefef",
        "muted": "#9c9c9c",
        "grid": "#303030",
        "surface": "#191919",
    },
}
# The arrow repeats the result, so it never depends on color, and marks games with no catches.
MARKERS = {"over": "▲", "under": "▼", "push": "="}
CONFIG = {"displayModeBar": False}
PLOT_WIDTH, MAX_BAR = 900, 24  # pixels; the width is an estimate for a typical window
MAX_LABELS = 14  # more games than this and only every second or third is labeled


def _style(fig: go.Figure, colors: dict[str, str], height: int) -> go.Figure:
    fig.update_layout(
        height=height,
        margin={"l": 40, "r": 80, "t": 40, "b": 40},
        paper_bgcolor=colors["surface"],
        plot_bgcolor=colors["surface"],
        font={"family": "system-ui, -apple-system, 'Segoe UI', sans-serif", "color": colors["ink"]},
        hoverlabel={"bgcolor": colors["surface"], "font": {"color": colors["ink"]}},
    )
    ticks = {"color": colors["muted"]}
    fig.update_xaxes(type="category", showgrid=False, tickfont=ticks, linecolor=colors["grid"])
    fig.update_yaxes(
        gridcolor=colors["grid"], zeroline=False, rangemode="tozero", tickfont=ticks, nticks=6
    )
    return fig


def _label(game: PastGame) -> str:
    # The year keeps Week 3 of two seasons apart.
    return f"W{game.week} '{game.season % 100}<br>{matchup(game)}"


def _gap(games: int) -> float:
    return max(0.1, 1 - MAX_BAR * games / PLOT_WIDTH)


def reception_chart(games: Sequence[PastGame], line: float | None, theme: str) -> go.Figure:
    """Draw receptions per game, colored by result against ``line`` if there is one."""
    colors = PALETTES[theme]
    labels = [_label(g) for g in games]
    results = [None if line is None else g.result(line) for g in games]
    fig = go.Figure()
    for result in MARKERS if line is not None else (None,):
        shown = [(x, g) for x, g, r in zip(labels, games, results, strict=True) if r == result]
        if not shown:
            continue
        fig.add_bar(
            x=[x for x, _ in shown],
            y=[g.receptions for _, g in shown],
            name=f"{MARKERS[result]} {result.title()}" if result else "Receptions",
            marker={"color": colors[result or "over"], "cornerradius": 4},
            text=[MARKERS[result]] * len(shown) if result else None,
            textposition="outside",
            textfont={"color": colors["muted"]},
            customdata=[[g.targets, g.receiving_yards] for _, g in shown],
            hovertemplate="%{x}<br><b>%{y} catches</b> on %{customdata[0]} targets"
            "<br>%{customdata[1]} yards<extra></extra>",
        )
    _style(fig, colors, 340)
    fig.update_layout(
        barmode="overlay",
        bargap=_gap(len(games)),
        showlegend=line is not None,
        legend={"orientation": "h", "y": 1.02, "yanchor": "bottom", "x": 0},
    )
    step = -(-len(labels) // MAX_LABELS)
    fig.update_xaxes(
        categoryorder="array", categoryarray=labels, tickvals=labels[::-step][::-1], tickangle=0
    )
    top = max([line or 0, *(g.receptions for g in games)])
    fig.update_yaxes(title="Receptions", range=[0, top * 1.15 + 0.5])
    if line is not None:
        fig.add_hline(
            y=line,
            line={"dash": "6px,4px", "width": 1.5, "color": colors["muted"]},
            annotation={
                "text": f"Line {line:g}",
                "x": 1,
                "xanchor": "left",
                "yanchor": "middle",
                "font": {"color": colors["ink"]},
            },
        )
    return fig


def trend_strip(log: Sequence[PastGame], theme: str) -> go.Figure:
    """Draw targets, catches and target share of the last five games side by side."""
    colors = PALETTES[theme]
    games = log[-5:]
    labels = [_label(g) for g in games]
    panels = (("Targets", "targets", ".0f"), ("Catches", "receptions", ".0f"))
    fig = make_subplots(
        rows=1, cols=3, subplot_titles=[*(p[0] for p in panels), "Share of team targets"]
    )
    for col, (title, key, fmt) in enumerate((*panels, ("Share", "target_share", ".0%")), 1):
        fig.add_scatter(
            x=labels,
            y=[getattr(g, key) for g in games],
            mode="lines+markers",
            name=title,
            line={"color": colors["over"], "width": 2},
            marker={"size": 9, "line": {"width": 2, "color": colors["surface"]}},
            hovertemplate=f"%{{x}}<br><b>%{{y:{fmt}}}</b> {title.lower()}<extra></extra>",
            row=1,
            col=col,
        )
    _style(fig, colors, 240)
    fig.update_layout(showlegend=False, margin={"r": 20})
    fig.update_yaxes(tickformat=".0%", row=1, col=3)
    fig.update_annotations(font={"size": 14, "color": colors["ink"]})
    return fig
