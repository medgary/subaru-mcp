"""The QA-03B entry point: help, refusals, and nothing sent by accident."""

import pytest

from subaru_mcp.hardware_qa03b.cli import main


def test_help_returns_zero(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--help"]) == 0
    assert "QA-03B" in capsys.readouterr().out


@pytest.mark.parametrize(
    "argv",
    [
        ["--host", "192.168.0.10", "--parameter", "p1"],
        ["--host", "192.168.0.10", "--parameter", "p1", "--parameter", "p2"],
        ["--accept-group-read", "--parameter", "p1", "--parameter", "p2"],
        # Five identifiers are one more than a group can carry.
        [
            "--host",
            "192.168.0.10",
            "--accept-group-read",
            "--parameter",
            "p1",
            "--parameter",
            "p2",
            "--parameter",
            "p3",
            "--parameter",
            "p4",
            "--parameter",
            "p63",
        ],
        # An address is not a parameter identifier.
        [
            "--host",
            "192.168.0.10",
            "--accept-group-read",
            "--parameter",
            "0x000007",
            "--parameter",
            "p2",
        ],
    ],
)
def test_refusals_exit_with_two(
    argv: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(argv) == 2
    assert "Invalid configuration" in capsys.readouterr().err
