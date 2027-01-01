"""QA-03B speaks only when told to, on two to four addresses, one run at a time.

Parameters are named by catalogue identifiers: an address on the command line is
exactly what the multibyte change removed.
"""

from pathlib import Path

import pytest

from subaru_mcp.hardware.config import EVIDENCE_DIRECTORY, _validate_output_path
from subaru_mcp.hardware_qa03b.config import (
    MAX_REPEAT,
    ConfigurationError,
    HelpRequested,
    parse_arguments,
    render_help,
)
from subaru_mcp.hardware_qa03b.runner import GROUP_PERIODS_MS, period_for


def _argv(*extra: str) -> list[str]:
    return ["--host", "192.168.0.10", *extra]


def _accept(*parameters: str, extra: tuple[str, ...] = ()) -> list[str]:
    arguments = _argv("--accept-group-read", *extra)
    for parameter in parameters:
        arguments += ["--parameter", parameter]
    return arguments


def test_two_parameters_are_enough() -> None:
    config = parse_arguments(_accept("p1", "p2"))
    assert config.parameters == ("p1", "p2")
    assert config.repeat == 20
    assert config.port == 35000


def test_four_parameters_are_the_limit() -> None:
    config = parse_arguments(_accept("p1", "p2", "p3", "p4"))
    assert len(config.parameters) == 4


def test_five_parameters_are_refused() -> None:
    with pytest.raises(ConfigurationError):
        parse_arguments(_accept("p1", "p2", "p3", "p4", "p70"))


def test_one_parameter_is_accepted_and_judged_later() -> None:
    # A two-byte parameter asks for two addresses, so one parameter on the
    # command line is legitimate; the wire size is decided with the catalog.
    assert parse_arguments(_accept("p8")).parameters == ("p8",)


def test_duplicates_are_refused() -> None:
    with pytest.raises(ConfigurationError):
        parse_arguments(_accept("p1", "p1"))


def test_an_address_is_not_a_parameter() -> None:
    # The approved set is named by identity; a raw address never reaches the wire.
    for bad in ("0x000007", "0E", "0x0E"):
        with pytest.raises(ConfigurationError):
            parse_arguments(_accept(bad))


def test_the_parameter_format_is_narrow() -> None:
    for bad in ("P1", "p 1", "p1 ", "", "parameter-1"):
        with pytest.raises(ConfigurationError):
            parse_arguments(_accept("p2", bad))


def test_acknowledgement_is_mandatory() -> None:
    with pytest.raises(ConfigurationError):
        parse_arguments(_argv("--parameter", "p1", "--parameter", "p2"))


def test_repeat_is_bounded() -> None:
    assert parse_arguments(_accept("p1", "p2", extra=("--repeat", "1"))).repeat == 1
    for bad in ("0", str(MAX_REPEAT + 1), "много", "-1"):
        with pytest.raises(ConfigurationError):
            parse_arguments(_accept("p1", "p2", extra=("--repeat", bad)))


def test_relative_output_is_refused() -> None:
    with pytest.raises(ConfigurationError):
        parse_arguments(_accept("p1", "p2", extra=("--output", "report.json")))


def test_the_evidence_directory_inside_the_project_is_allowed(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    evidence = root / EVIDENCE_DIRECTORY
    evidence.mkdir(parents=True)
    output = _validate_output_path(evidence / "report.json", root)
    assert output == evidence / "report.json"


def test_any_other_directory_inside_the_project_is_refused(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    other = root / "reports"
    other.mkdir(parents=True)
    with pytest.raises(ConfigurationError):
        _validate_output_path(other / "report.json", root)


def test_the_evidence_directory_still_has_to_exist(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    with pytest.raises(ConfigurationError):
        _validate_output_path(root / EVIDENCE_DIRECTORY / "report.json", root)


def test_help_is_a_request_not_an_error() -> None:
    with pytest.raises(HelpRequested):
        parse_arguments(["--help"])
    assert "--accept-group-read" in render_help()
    assert "--parameter p1 --parameter p2" in render_help()
    assert "--address" not in render_help()


@pytest.mark.parametrize("size", sorted(GROUP_PERIODS_MS))
def test_every_size_has_a_period(size: int) -> None:
    assert period_for(size) == GROUP_PERIODS_MS[size]


@pytest.mark.parametrize("size", [1, 5, 0])
def test_a_size_outside_the_range_has_no_period(size: int) -> None:
    with pytest.raises(ValueError):
        period_for(size)
