"""Tests for the command-line entry point."""

import argparse
from datetime import datetime
from pathlib import Path

import pytest

from wr_props.cli import main, parse_seasons
from wr_props.db.store import RunRecord


def test_help_lists_commands(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["--help"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    assert "ingest" in out
    assert "run" in out


@pytest.mark.parametrize(
    ("status", "code"), [("success", 0), ("skipped", 0), ("partial", 2), ("failed", 1)]
)
def test_run_exit_code_and_log_file_show_the_outcome(
    status: str, code: int, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    run = RunRecord("run", datetime(2024, 9, 8), [2024], status, warnings=["look here"])
    monkeypatch.setattr("wr_props.cli.nflverse.configure", lambda: None)
    monkeypatch.setattr("wr_props.cli.run_scheduled", lambda *_, **__: run)
    log = tmp_path / "logs" / "run.log"
    for _ in range(2):
        assert main(["run", "--log-file", str(log)]) == code
    text = log.read_text(encoding="utf-8")
    assert text.count("look here") == text.count(f"run: {status}") == 2


def test_parse_seasons() -> None:
    assert parse_seasons("2024") == [2024]
    assert parse_seasons("2016-2018") == [2016, 2017, 2018]


@pytest.mark.parametrize("text", ["abc", "2018-2016", "1999"])
def test_bad_seasons_are_rejected(text: str) -> None:
    with pytest.raises(argparse.ArgumentTypeError):
        parse_seasons(text)


def test_failed_ingest_exits_nonzero(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    def fail(*_: object) -> None:
        raise ConnectionError("offline")

    monkeypatch.setattr("wr_props.cli.nflverse.configure", lambda: None)
    monkeypatch.setattr("wr_props.cli.run_ingest", fail)
    assert main(["ingest", "--seasons", "2024", "--data-dir", str(tmp_path)]) == 1
    assert "offline" in capsys.readouterr().err
