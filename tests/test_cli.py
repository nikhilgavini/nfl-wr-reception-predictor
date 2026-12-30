"""Tests for the command-line entry point."""

import argparse
from pathlib import Path

import pytest

from wr_props.cli import main, parse_seasons


def test_help_lists_commands(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["--help"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    assert "ingest" in out
    assert "run" in out


def test_unimplemented_commands_fail(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["run", "--window", "thu-mon", "--force"]) == 1
    assert "not implemented" in capsys.readouterr().err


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
