"""Strict local configuration for the QA-03B run of the product group path."""

from __future__ import annotations

import argparse
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Never

from subaru_mcp.hardware.config import (
    ConfigurationError,
    HelpRequested,
    _default_repository_root,
    _parse_host,
    _parse_port,
    _parse_timeout,
    _validate_output_path,
)
from subaru_mcp.ssm.group import MAX_GROUP_ADDRESSES

__all__ = [
    "MAX_REPEAT",
    "ConfigurationError",
    "GroupConfig",
    "HelpRequested",
    "parse_arguments",
    "render_help",
]

_PARAMETER = re.compile(r"[a-z][a-z0-9]{0,15}")
MAX_REPEAT = 100
DEFAULT_REPEAT = 20

_ACKNOWLEDGEMENT_MISSING = "A group read must be acknowledged with --accept-group-read"
# A parameter names one catalogue entry, and a two-byte entry already spans two
# addresses, so one identifier on the command line is legitimate; the wire size
# is judged after the catalog is read.
MIN_PARAMETERS = 1
MAX_PARAMETERS = MAX_GROUP_ADDRESSES
_PARAMETER_COUNT = f"Expected {MIN_PARAMETERS} to {MAX_PARAMETERS} parameter IDs"
_PARAMETER_FORMAT = "Expected parameter IDs such as p8"
_PARAMETER_DUPLICATE = "Expected distinct parameter IDs"
_REPEAT_RANGE = f"Expected 1 to {MAX_REPEAT} repetitions"


@dataclass(frozen=True)
class GroupConfig:
    host: str
    port: int
    timeout: float
    parameters: tuple[str, ...]
    repeat: int
    output: Path | None
    timings: bool = False


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Never:
        raise ConfigurationError("Invalid command line")

    def exit(self, status: int = 0, message: str | None = None) -> Never:
        raise ConfigurationError("Invalid command line")


def _parser() -> argparse.ArgumentParser:
    parser = _Parser(
        prog="python -m subaru_mcp.hardware_qa03b",
        add_help=False,
        allow_abbrev=False,
    )
    parser.add_argument("--host")
    parser.add_argument("--port", default="35000")
    parser.add_argument("--timeout", default="5")
    parser.add_argument("--parameter", action="append")
    parser.add_argument("--repeat", default=str(DEFAULT_REPEAT))
    parser.add_argument("--output")
    parser.add_argument("--timings", action="store_true")
    parser.add_argument("--accept-group-read", action="store_true")
    parser.add_argument("--help", action="store_true")
    return parser


def parse_arguments(argv: Sequence[str]) -> GroupConfig:
    if not isinstance(argv, Sequence) or isinstance(argv, (str, bytes)):
        raise ConfigurationError("Invalid command line")
    parser = _parser()
    try:
        namespace = parser.parse_args(list(argv))
    except SystemExit as error:  # pragma: no cover - the parser raises instead
        raise ConfigurationError("Invalid command line") from error
    if namespace.help:
        raise HelpRequested
    if not namespace.accept_group_read:
        raise ConfigurationError(_ACKNOWLEDGEMENT_MISSING)
    if namespace.host is None:
        raise ConfigurationError("Missing --host")
    parameters = _parameters(namespace.parameter)
    output = None
    if namespace.output is not None:
        candidate = Path(namespace.output)
        if not candidate.is_absolute():
            raise ConfigurationError("Output path must be absolute")
        output = _validate_output_path(candidate, _default_repository_root())
    return GroupConfig(
        host=_parse_host(namespace.host),
        port=_parse_port(namespace.port),
        timeout=_parse_timeout(namespace.timeout),
        parameters=parameters,
        repeat=_repeat(namespace.repeat),
        output=output,
        timings=bool(namespace.timings),
    )


def _parameters(raw: list[str] | None) -> tuple[str, ...]:
    if raw is None or not (MIN_PARAMETERS <= len(raw) <= MAX_PARAMETERS):
        raise ConfigurationError(_PARAMETER_COUNT)
    parameters: list[str] = []
    for value in raw:
        if not isinstance(value, str) or _PARAMETER.fullmatch(value) is None:
            raise ConfigurationError(_PARAMETER_FORMAT)
        parameters.append(value)
    if len(set(parameters)) != len(parameters):
        raise ConfigurationError(_PARAMETER_DUPLICATE)
    return tuple(parameters)


def _repeat(raw: str) -> int:
    if not isinstance(raw, str) or re.fullmatch(r"[0-9]{1,3}", raw) is None:
        raise ConfigurationError(_REPEAT_RANGE)
    repeat = int(raw)
    if not 1 <= repeat <= MAX_REPEAT:
        raise ConfigurationError(_REPEAT_RANGE)
    return repeat


def render_help() -> str:
    return (
        "QA-03B: the product group path, repeated, on the car.\n"
        "\n"
        "Usage:\n"
        "  python -m subaru_mcp.hardware_qa03b --host <ip>\n"
        "      --parameter p1 --parameter p2\n"
        "      [--parameter p3] [--parameter p4]\n"
        "      [--repeat 20] [--port 35000] [--timeout 5]\n"
        "      [--output <absolute path>] [--timings] --accept-group-read\n"
        "\n"
        "Parameters are named by their identifiers in the trusted catalog; the\n"
        "addresses behind them are never taken from the command line. A one-byte\n"
        "parameter occupies one address, a two-byte parameter two adjacent ones,\n"
        "high byte first.\n"
        "\n"
        "This runs the product path: the read policy is bound to the identity the\n"
        "ECU reports, and the group is only sent if the policy carries a grant for\n"
        "exactly the resulting addresses in exactly this order. There is no\n"
        "fallback to single reads and no retry of a refused group.\n"
        "\n"
        "One invocation covers one group of two to four addresses: p1 and p2, or\n"
        "p8 and p12, which are two-byte each. The period between reads follows the\n"
        "wire size: 300 ms for two and three addresses, 450 ms for four.\n"
        "\n"
        "Ignition on, engine off. Stop on the first refusal.\n"
        "\n"
        "The report names no VIN and no ROM identifier: identity is a length and\n"
        "a truncated SHA-256 of the answer. Evidence stays out of Git: write it to\n"
        "any local directory, or to qa-evidence inside the project, which is\n"
        "ignored by version control.\n"
        "\n"
        "--timings prints frame-level marks for every read, not only the failed\n"
        "ones. The report carries them either way.\n"
    )
