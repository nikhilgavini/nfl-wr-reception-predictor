"""Turn results into the words both frontends show."""

from datetime import UTC, datetime
from typing import Protocol

from wr_props.scheduler.season import EASTERN

ROUNDS = {"WC": "Wild Card", "DIV": "Divisional", "CON": "Conference", "SB": "Super Bowl"}


class Game(Protocol):
    """A game seen from one team's side."""

    @property
    def opponent(self) -> str: ...
    @property
    def at_home(self) -> bool: ...
    @property
    def neutral_site(self) -> bool: ...


def eastern(moment: datetime) -> str:
    """Format naive UTC as US Eastern, such as ``Sun, Jan 3, 1:00 PM ET``."""
    local = moment.replace(tzinfo=UTC).astimezone(EASTERN)
    clock = f"{local:%I:%M %p}".lstrip("0")
    return f"{local:%a, %b} {local.day}, {clock} ET"


def matchup(game: Game) -> str:
    """Return the opponent as ``vs DET``, or ``@ DET`` for a road game."""
    return f"{'vs' if game.at_home or game.neutral_site else '@'} {game.opponent}"


def week_name(week: int, game_type: str) -> str:
    """Return ``Week 7``, or the round's name in the playoffs."""
    return ROUNDS.get(game_type, f"Week {week}")


def american_odds(odds: int | None) -> str:
    """Return American odds with their sign, or ``n/a``."""
    return "n/a" if odds is None else f"{odds:+d}"
