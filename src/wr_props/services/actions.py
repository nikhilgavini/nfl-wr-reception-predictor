"""Things a user can do: save, remove and import lines, and start an update.

Problems are returned as messages for the user, not raised.
"""

import csv
import os
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import duckdb

from wr_props.db import store
from wr_props.ingest.lines import import_lines, save_manual_line
from wr_props.models.scoring import run_score
from wr_props.services.receivers import Receiver

UPDATE_TIMEOUT = 600  # seconds


@dataclass(frozen=True)
class Message:
    """One outcome to show the user."""

    level: Literal["success", "info", "warning", "error"]
    text: str


@dataclass(frozen=True)
class LineChange:
    """What came of a request to change lines. Scoring can fail after the lines were saved."""

    saved: bool
    messages: list[Message]


def save_line(data_dir: Path, model_dir: Path, wr: Receiver, line: float) -> LineChange:
    """Save a line entered by hand and rescore."""
    return _change_lines(
        data_dir,
        model_dir,
        lambda: save_manual_line(data_dir, wr.game_id, wr.player_id, line),
        f"Saved {line:g} for {wr.name}.",
    )


def remove_line(data_dir: Path, model_dir: Path, wr: Receiver) -> LineChange:
    """Remove the line entered by hand and rescore."""
    return _change_lines(
        data_dir,
        model_dir,
        lambda: save_manual_line(data_dir, wr.game_id, wr.player_id, None),
        f"Removed your line for {wr.name}.",
    )


def import_csv(data_dir: Path, model_dir: Path, content: bytes) -> LineChange:
    """Import the lines in an uploaded CSV file, rescore, and count what was saved."""
    counts: dict[str, int] = {}

    def job() -> store.RunRecord:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "upload.csv"
            path.write_bytes(content)
            run = import_lines(data_dir, path)
        counts.update(run.row_counts["reception_lines"])
        return run

    change = _change_lines(
        data_dir, model_dir, job, "The file was read and predictions were updated."
    )
    if counts:
        text = f"{counts['received']} lines saved, {counts['skipped']} rows skipped."
        change.messages.append(Message("info", text))
    return change


def _change_lines(
    data_dir: Path, model_dir: Path, job: Callable[[], store.RunRecord], success: str
) -> LineChange:
    """Run ``job``, then score again so the saved prediction uses the new lines.

    Another user's change can land in between. That is fine: every scoring covers all lines.
    """
    try:
        run = job()
    except (ValueError, OSError, csv.Error, duckdb.Error) as exc:
        return LineChange(False, [Message("error", f"No line was changed: {exc}")])
    messages = [Message("warning", warning) for warning in run.warnings]
    try:
        scored = run_score(data_dir, model_dir)
    except (ValueError, OSError, duckdb.Error) as exc:
        text = f"{success} But predictions could not be updated: {exc}"
        return LineChange(True, [*messages, Message("error", text)])
    messages += [Message("warning", warning) for warning in scored.warnings]
    return LineChange(True, [*messages, Message("success", success)])


def run_update(data_dir: Path, model_dir: Path) -> Message:
    """Run the scheduled job in its own process, so a crash cannot take the app down."""
    command = [sys.executable, "-m", "wr_props.cli", "run", "--force"]
    command += ["--data-dir", str(data_dir), "--model-dir", str(model_dir)]
    try:
        done = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=os.environ | {"PYTHONIOENCODING": "utf-8"},
            timeout=UPDATE_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        return Message("error", f"The update was stopped after {UPDATE_TIMEOUT // 60} minutes.")
    if done.returncode == 0:
        return Message("success", "Data and predictions updated.")
    # The command logs warnings and errors, and nothing else, to stderr.
    details = f"\n\n```\n{done.stderr.strip()}\n```"
    if done.returncode == 2:
        return Message("warning", f"Updated with gaps:{details}")
    return Message("error", f"The update failed:{details}")
