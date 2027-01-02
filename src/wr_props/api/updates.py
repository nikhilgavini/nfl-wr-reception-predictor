"""Runs updates inside the app, one at a time, on request and on schedule.

They cannot be separate processes, because DuckDB lets only one process open the database.
"""

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Literal
from uuid import uuid4

from wr_props.db import store
from wr_props.scheduler.timetable import is_due

logger = logging.getLogger(__name__)

MARKER_FILENAME = "last_update_started"
CHECK_EVERY = 20.0  # seconds
STOP_TIMEOUT = 30.0  # seconds; an update takes about 10
State = Literal["running", "success", "partial", "failed", "skipped"]


@dataclass(frozen=True)
class Update:
    """One update since the app started. ``messages`` are its warnings and errors."""

    id: str
    state: State
    started_at: datetime
    finished_at: datetime | None
    messages: list[str]


class Updater:
    """Starts updates in the background. ``job`` takes whether to run in the off-season too.

    The time of the last start is kept in a file. It is written first, so an update that takes
    the whole app down is not tried again at every restart.
    """

    def __init__(self, job: Callable[[bool], store.RunRecord], data_dir: Path) -> None:
        self._job = job
        self._marker = data_dir / MARKER_FILENAME
        self._last_started = self._read_marker()
        self._current: Update | None = None
        self._lock = threading.Lock()  # guards the two fields above
        self._worker: threading.Thread | None = None
        self._clock: threading.Thread | None = None
        self._stopping = threading.Event()

    @property
    def current(self) -> Update | None:
        """The running update, or else the last one."""
        with self._lock:
            return self._current

    def start(self, *, force: bool) -> Update:
        """Start an update and return it. If one is running, return that one instead."""
        with self._lock:
            if self._current and self._current.state == "running":
                return self._current
            now = store.utc_now()
            self._last_started = now
            self._write_marker(now)
            self._current = Update(str(uuid4()), "running", now, None, [])
            self._worker = threading.Thread(
                target=self._run, args=(self._current, force), name="update", daemon=True
            )
            self._worker.start()
            return self._current

    def start_if_due(self) -> None:
        """Start the scheduled update if its time has come."""
        with self._lock:
            last_started = self._last_started
        if is_due(last_started, store.utc_now()):
            self.start(force=False)

    def follow_schedule(self) -> None:
        """Start scheduled updates from now until ``stop``."""
        self._clock = threading.Thread(target=self._watch_clock, name="schedule", daemon=True)
        self._clock.start()

    def stop(self) -> None:
        """Stop the schedule and give a running update time to finish.

        Each step saves in one transaction, so cutting one off loses nothing already saved.
        """
        self._stopping.set()
        for thread in (self._clock, self._worker):
            if thread:
                thread.join(STOP_TIMEOUT)

    def _run(self, update: Update, force: bool) -> None:
        state: State = "failed"
        try:
            run = self._job(force)
            messages = [m for m in (run.error, *run.warnings) if m]
            if run.status in ("success", "partial", "skipped"):
                state = run.status  # type: ignore[assignment]
        except Exception as exc:
            logger.exception("update failed")
            messages = [f"{type(exc).__name__}: {exc}"]
        for message in messages:
            logger.warning("%s", message)
        logger.info("update: %s", state)
        with self._lock:
            self._current = replace(
                update, state=state, finished_at=store.utc_now(), messages=messages
            )

    def _watch_clock(self) -> None:
        # Looking at the clock often, not sleeping until the next slot, copes with the Jetson
        # starting on the wrong time and correcting it later.
        while not self._stopping.is_set():
            try:
                self.start_if_due()
            except Exception:
                logger.exception("the scheduled update could not start")
            self._stopping.wait(CHECK_EVERY)

    def _read_marker(self) -> datetime | None:
        try:
            return datetime.fromisoformat(self._marker.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def _write_marker(self, now: datetime) -> None:
        try:
            self._marker.write_text(now.isoformat(), encoding="utf-8")
        except OSError as exc:
            logger.warning("could not save when the update started: %s", exc)
