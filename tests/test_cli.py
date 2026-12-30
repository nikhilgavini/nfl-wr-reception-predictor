"""Tests for the command-line entry point."""

import pytest

from wr_props.cli import main


def test_help_lists_commands(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exc:
        main(["--help"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    assert "ingest" in out
    assert "run" in out


@pytest.mark.parametrize(
    "argv", [["ingest", "--seasons", "2024", "2025"], ["run", "--window", "thu-mon", "--force"]]
)
def test_unimplemented_commands_fail(argv: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    assert main(argv) == 1
    assert "not implemented" in capsys.readouterr().err
