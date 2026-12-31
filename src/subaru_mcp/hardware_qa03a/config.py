"""Strict local configuration for the QA-03A manual group read."""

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
from subaru_mcp.ssm.segmented import MAX_SEGMENTED_ADDRESSES, MIN_SEGMENTED_ADDRESSES

__all__ = [
    "ConfigurationError",
    "HelpRequested",
    "SegmentedConfig",
    "parse_arguments",
    "render_help",
]

_ADDRESS = re.compile(r"(?:0[xX])?[0-9A-Fa-f]{1,6}")

_ACKNOWLEDGEMENT_MISSING = (
    "Manual framing must be acknowledged with --accept-manual-framing"
)
_ADDRESS_COUNT = (
    f"Expected {MIN_SEGMENTED_ADDRESSES} to {MAX_SEGMENTED_ADDRESSES} addresses"
)
_ADDRESS_FORMAT = "Expected hexadecimal addresses such as 0x000007"
_ADDRESS_DUPLICATE = "Expected distinct addresses"


@dataclass(frozen=True)
class SegmentedConfig:
    host: str
    port: int
    timeout: float
    addresses: tuple[int, ...]
    output: Path | None


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Never:
        raise ConfigurationError("Invalid command line")

    def exit(self, status: int = 0, message: str | None = None) -> Never:
        raise ConfigurationError("Invalid command line")


def _parser() -> argparse.ArgumentParser:
    parser = _Parser(
        prog="python -m subaru_mcp.hardware_qa03a",
        add_help=False,
        allow_abbrev=False,
    )
    parser.add_argument("--host")
    parser.add_argument("--port", default="35000")
    parser.add_argument("--timeout", default="5")
    parser.add_argument("--address", action="append")
    parser.add_argument("--output")
    parser.add_argument("--accept-manual-framing", action="store_true")
    parser.add_argument("--help", action="store_true")
    return parser


def parse_arguments(argv: Sequence[str]) -> SegmentedConfig:
    if not isinstance(argv, Sequence) or isinstance(argv, (str, bytes)):
        raise ConfigurationError("Invalid command line")
    parser = _parser()
    try:
        namespace = parser.parse_args(list(argv))
    except SystemExit as error:  # pragma: no cover - the parser raises instead
        raise ConfigurationError("Invalid command line") from error
    if namespace.help:
        raise HelpRequested
    if not namespace.accept_manual_framing:
        raise ConfigurationError(_ACKNOWLEDGEMENT_MISSING)
    if namespace.host is None:
        raise ConfigurationError("Missing --host")
    addresses = _addresses(namespace.address)
    output = None
    if namespace.output is not None:
        candidate = Path(namespace.output)
        if not candidate.is_absolute():
            raise ConfigurationError("Output path must be absolute")
        output = _validate_output_path(candidate, _default_repository_root())
    return SegmentedConfig(
        host=_parse_host(namespace.host),
        port=_parse_port(namespace.port),
        timeout=_parse_timeout(namespace.timeout),
        addresses=addresses,
        output=output,
    )


def _addresses(raw: list[str] | None) -> tuple[int, ...]:
    if raw is None or not (
        MIN_SEGMENTED_ADDRESSES <= len(raw) <= MAX_SEGMENTED_ADDRESSES
    ):
        raise ConfigurationError(_ADDRESS_COUNT)
    addresses: list[int] = []
    for value in raw:
        if not isinstance(value, str) or _ADDRESS.fullmatch(value) is None:
            raise ConfigurationError(_ADDRESS_FORMAT)
        address = int(value, 16)
        if address > 0xFFFFFF:
            raise ConfigurationError(_ADDRESS_FORMAT)
        addresses.append(address)
    if len(set(addresses)) != len(addresses):
        raise ConfigurationError(_ADDRESS_DUPLICATE)
    return tuple(addresses)


def render_help() -> str:
    return (
        "QA-03A: one manual segmented SSM2 group read.\n"
        "\n"
        "Usage:\n"
        "  python -m subaru_mcp.hardware_qa03a --host <ip>\n"
        "      --address 0x000007 --address 0x000008\n"
        "      [--address 0x000009] [--address 0x00000A]\n"
        "      [--port 35000] [--timeout 5] [--output <absolute path>]\n"
        "      --accept-manual-framing\n"
        "\n"
        "The adapter cannot send a body longer than seven bytes in ATCAF1, so the\n"
        "request is split by hand: ATCAF0, a first frame, the flow control of the\n"
        "ECU and the continuation frames. Two to four one-byte addresses are read\n"
        "once; there are no repetitions and no automatic fallback.\n"
        "\n"
        "Ignition on, engine off. Stop if the ECU asks to wait, reports an\n"
        "overflow, or does not answer within the flow control window.\n"
        "\n"
        "The report names no VIN and no ROM identifier: identity is a length and a\n"
        "truncated SHA-256 of the answer. Evidence stays out of Git: any local\n"
        "directory, or qa-evidence inside the project, which is ignored.\n"
    )
