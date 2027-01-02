"""Tests for the command-line entry point."""

import argparse
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import pytest

from wr_props.api.security import SignIn
from wr_props.cli import build_parser, main, parse_seasons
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


def test_only_problems_go_to_stderr(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    run = RunRecord("score", datetime(2024, 9, 8), [2024], "partial", warnings=["look here"])
    monkeypatch.setattr("wr_props.cli.run_score", lambda *_: run)
    assert main(["score", "--data-dir", str(tmp_path)]) == 2
    out, err = capsys.readouterr()
    assert out == "INFO: score: partial\n"
    assert err == "WARNING: look here\n"


def test_log_file_works_when_started_as_a_module(tmp_path: Path) -> None:
    """The scheduled task starts it this way, which changes the module's ``__name__``."""
    log = tmp_path / "run.log"
    command = [sys.executable, "-m", "wr_props.cli", "run", "--log-file", str(log)]
    done = subprocess.run([*command, "--data-dir", str(tmp_path)], capture_output=True)
    assert done.returncode == 1
    assert "ERROR: run failed: FileNotFoundError: no database" in log.read_text(encoding="utf-8")


def test_folders_come_from_flags_then_environment_then_defaults(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def folders(*flags: str) -> tuple[Path, Path]:
        args = build_parser().parse_args(["score", *flags])
        return args.data_dir, args.model_dir

    monkeypatch.delenv("WR_PROPS_DATA_DIR", raising=False)
    monkeypatch.setenv("WR_PROPS_MODEL_DIR", "")
    assert folders() == (Path("data"), Path("models"))
    monkeypatch.setenv("WR_PROPS_DATA_DIR", "d")
    monkeypatch.setenv("WR_PROPS_MODEL_DIR", "m")
    assert folders() == (Path("d"), Path("m"))
    assert folders("--data-dir", "flag") == (Path("flag"), Path("m"))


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


def test_set_password_saves_only_a_hash_and_keeps_other_lines(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    def enter(*typed: str) -> int:
        answers = iter(typed)
        monkeypatch.setattr("wr_props.cli.getpass.getpass", lambda _: next(answers))
        return main(["set-password", "--env-file", str(env)])

    env = tmp_path / ".env"
    env.write_text("OTHER=1\n", encoding="utf-8")
    assert enter("correct horse", "different") == 1
    assert enter("short", "short") == 1
    assert env.read_text(encoding="utf-8") == "OTHER=1\n"
    for password in ("correct horse", "another one"):
        assert enter(password, password) == 0
    other, saved = env.read_text(encoding="utf-8").splitlines()
    assert other == "OTHER=1"
    name, _, quoted = saved.partition("=")
    assert name == "WR_PROPS_PASSWORD_HASH"
    assert SignIn(quoted.strip("'")).check_password("another one", "")
    assert "another one" not in "".join(capsys.readouterr()) + saved


def test_serve_without_a_password_says_what_to_do(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    monkeypatch.setattr("wr_props.cli.nflverse.configure", lambda: None)
    monkeypatch.delenv("WR_PROPS_PASSWORD_HASH", raising=False)
    assert main(["serve", "--data-dir", str(tmp_path)]) == 1
    assert "wr-props set-password" in capsys.readouterr().err
