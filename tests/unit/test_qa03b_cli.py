"""The QA-03B entry point: help, refusals, and nothing sent by accident."""

import pytest

from subaru_mcp.hardware_qa03b.cli import main


def test_help_returns_zero(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--help"]) == 0
    assert "QA-03B" in capsys.readouterr().out


@pytest.mark.parametrize(
    "argv",
    [
        ["--host", "192.168.0.10", "--address", "0x000007"],
        ["--host", "192.168.0.10", "--address", "0x000007", "--address", "0x000008"],
        ["--accept-group-read", "--address", "0x000007", "--address", "0x000008"],
        [
            "--host",
            "192.168.0.10",
            "--accept-group-read",
            "--address",
            "0x000001",
            "--address",
            "0x000002",
            "--address",
            "0x000003",
            "--address",
            "0x000004",
            "--address",
            "0x000005",
        ],
    ],
)
def test_refusals_exit_with_two(
    argv: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(argv) == 2
    assert "Invalid configuration" in capsys.readouterr().err
