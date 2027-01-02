"""When scheduled updates are due, in US Eastern time."""

from datetime import UTC, date, datetime, time, timedelta

from wr_props.scheduler.season import EASTERN

WEEKDAY_HOURS = (8, 11, 14, 17, 20)
SUNDAY_HOURS = tuple(range(8, 21))
SUNDAY = 6


def slots(day: date) -> list[datetime]:
    """Return the times of one Eastern day's updates as naive UTC, earliest first."""
    hours = SUNDAY_HOURS if day.weekday() == SUNDAY else WEEKDAY_HOURS
    return [
        datetime.combine(day, time(hour), EASTERN).astimezone(UTC).replace(tzinfo=None)
        for hour in hours
    ]


def latest_slot(now: datetime) -> datetime:
    """Return the last time an update was due, up to and including naive UTC ``now``."""
    today = now.replace(tzinfo=UTC).astimezone(EASTERN).date()
    return max(s for s in slots(today - timedelta(days=1)) + slots(today) if s <= now)


def is_due(last_started: datetime | None, now: datetime) -> bool:
    """Return whether no update has started since the latest slot.

    This also catches up after the app was off. A start in the future means that the clock was
    wrong, so it does not count.
    """
    return last_started is None or not latest_slot(now) <= last_started <= now
