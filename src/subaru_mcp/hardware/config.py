"""Local configuration and strict probe-report validation."""

from __future__ import annotations

import argparse
import ipaddress
import json
import math
import os
import re
import stat
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, NoReturn

from subaru_mcp.elm.driver import ElmProtocolError
from subaru_mcp.elm.protocol import parse_protocol_code

_REPORT_KEYS = frozenset({"status", "adapter", "ecu_protocol", "steps", "host", "port"})
_PROTOCOL_KEYS = frozenset({"name", "code", "automatic", "family"})
_STEP_KEYS = frozenset({"command", "response", "elapsed_ms"})
_STEP_COMMANDS = ("ATI", "ATE0", "ATL0", "ATS0")
EVIDENCE_DIRECTORY = "qa-evidence"
_ALLOWED_NETWORKS = tuple(
    ipaddress.IPv4Network(value)
    for value in (
        "127.0.0.0/8",
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
    )
)
_PORT = re.compile(r"(?:0|[1-9][0-9]{0,4})")
_TIMEOUT = re.compile(r"(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?")
_PROTOCOL_CODE = re.compile(r"[1-9A-C]")
_MAX_REPORT_BYTES = 64 * 1024
_AUTO_PREFIX = re.compile(r"^auto\b(?:\s*[:;,\-–—/]\s*|\s+)")
_HYPHEN_SPACING = re.compile(r"\s*-\s*")
_KLINE_MARKERS = (
    re.compile(r"(?<![a-z0-9])iso 9141-2(?![a-z0-9])"),
    re.compile(r"(?<![a-z0-9])iso 14230-4(?![a-z0-9])"),
)
_CAN_MARKERS = (re.compile(r"(?<![a-z0-9])iso 15765-4(?![a-z0-9])"),)


class Operation(StrEnum):
    INVENTORY = "inventory"
    SNAPSHOT = "snapshot"
    SSM_ID = "ssm-id"


class ConfigurationError(ValueError):
    """Invalid local configuration; the message contains no user data."""


class HelpRequested(Exception):
    """The caller requested the network-free help page."""


@dataclass(frozen=True)
class ProbeProtocol:
    name: str
    code: str
    automatic: bool
    family: str


@dataclass(frozen=True)
class ProbeEvidence:
    adapter: str
    protocol: ProbeProtocol


@dataclass(frozen=True)
class HardwareConfig:
    operation: Operation
    host: str
    port: int
    timeout: float
    probe: ProbeEvidence
    output: Path
    confirm_ssm: str | None


class _SafeArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        del message
        raise ConfigurationError("Invalid local configuration")


def _parser() -> argparse.ArgumentParser:
    parser = _SafeArgumentParser(
        prog="python -m subaru_mcp.hardware",
        description=(
            "Read-only Hardware QA-01 diagnostic CLI. "
            "Use only after HW-03 and explicit owner approval."
        ),
        add_help=False,
        allow_abbrev=False,
    )
    parser.add_argument(
        "operation",
        choices=[item.value for item in Operation],
        help="inventory, snapshot, or ssm-id",
    )
    parser.add_argument("-h", "--help", action="store_true", help="show this help")
    parser.add_argument(
        "--host",
        action="append",
        required=True,
        metavar="IPV4",
        help="canonical local IPv4 of the approved adapter",
    )
    parser.add_argument(
        "--port",
        action="append",
        required=True,
        metavar="PORT",
        help="approved adapter TCP port (1..65535)",
    )
    parser.add_argument(
        "--probe-report",
        action="append",
        required=True,
        metavar="PATH",
        help="local successful B.json from the standard probe",
    )
    parser.add_argument(
        "--output",
        action="append",
        required=True,
        metavar="PATH",
        help="new local JSON path outside the repository, or in qa-evidence inside it",
    )
    parser.add_argument(
        "--timeout",
        action="append",
        metavar="SECONDS",
        help="per-I/O timeout in (0, 30]; default 5",
    )
    parser.add_argument(
        "--confirm-read",
        action="count",
        default=0,
        help="explicit confirmation for current-run ECU reads",
    )
    parser.add_argument(
        "--confirm-ssm",
        action="append",
        metavar="CAN|KLINE",
        help="required SSM candidate confirmation for ssm-id",
    )
    return parser


def render_help() -> str:
    return _parser().format_help()


def _wants_help(argv: Sequence[str]) -> bool:
    return any(value in ("-h", "--help") for value in argv)


def _one_option(values: list[str] | None) -> str:
    if values is None or len(values) != 1:
        raise ConfigurationError("Invalid local configuration")
    return values[0]


def _parse_host(raw: str) -> str:
    if not isinstance(raw, str) or not raw:
        raise ConfigurationError("Invalid local configuration")
    if any(char.isspace() or ord(char) < 32 for char in raw):
        raise ConfigurationError("Invalid local configuration")
    try:
        address = ipaddress.IPv4Address(raw)
    except (ipaddress.AddressValueError, ValueError):
        raise ConfigurationError("Invalid local configuration") from None
    if str(address) != raw:
        raise ConfigurationError("Invalid local configuration")
    if not any(address in network for network in _ALLOWED_NETWORKS):
        raise ConfigurationError("Invalid local configuration")
    return raw


def _parse_port(raw: str) -> int:
    if not isinstance(raw, str) or _PORT.fullmatch(raw) is None:
        raise ConfigurationError("Invalid local configuration")
    port = int(raw)
    if not 1 <= port <= 65535 or str(port) != raw:
        raise ConfigurationError("Invalid local configuration")
    return port


def _parse_timeout(raw: str | None) -> float:
    if raw is None:
        return 5.0
    if not isinstance(raw, str) or _TIMEOUT.fullmatch(raw) is None:
        raise ConfigurationError("Invalid local configuration")
    try:
        timeout = float(raw)
    except (OverflowError, ValueError):
        raise ConfigurationError("Invalid local configuration") from None
    if not math.isfinite(timeout) or not 0 < timeout <= 30:
        raise ConfigurationError("Invalid local configuration")
    return timeout


def _default_repository_root() -> Path:
    source = Path(__file__).resolve()
    for parent in source.parents:
        if (parent / "pyproject.toml").is_file() and (parent / "src").is_dir():
            return parent
    return source.parents[3]


def _reject_reparse_points(path: Path) -> None:
    for candidate in reversed(path.parents):
        try:
            metadata = os.lstat(candidate)
        except OSError:
            raise ConfigurationError("Invalid local configuration") from None
        if (
            stat.S_ISLNK(metadata.st_mode)
            or not stat.S_ISDIR(metadata.st_mode)
            or candidate.is_junction()
        ):
            raise ConfigurationError("Invalid local configuration")
    try:
        metadata = os.lstat(path)
    except FileNotFoundError:
        return
    except OSError:
        raise ConfigurationError("Invalid local configuration") from None
    if stat.S_ISLNK(metadata.st_mode) or path.is_junction():
        raise ConfigurationError("Invalid local configuration")


def _reject_remote_drive(path: Path) -> None:
    if os.name != "nt":
        return
    import ctypes

    drive = os.path.splitdrive(str(path))[0]
    if not drive:
        raise ConfigurationError("Invalid local configuration")
    try:
        get_drive_type = ctypes.WinDLL("kernel32", use_last_error=True).GetDriveTypeW
        get_drive_type.argtypes = [ctypes.c_wchar_p]
        get_drive_type.restype = ctypes.c_uint
        drive_type = get_drive_type(drive + "\\")
    except (AttributeError, OSError):
        raise ConfigurationError("Invalid local configuration") from None
    if drive_type == 4:
        raise ConfigurationError("Invalid local configuration")


def _validate_local_path(raw: str) -> Path:
    if not isinstance(raw, str) or not raw or "\x00" in raw:
        raise ConfigurationError("Invalid local configuration")
    if raw.startswith(("\\\\", "//", "\\?\\", "\\.\\")):
        raise ConfigurationError("Invalid local configuration")
    path = Path(raw)
    if os.name == "nt":
        drive, _ = os.path.splitdrive(raw)
        if (
            len(drive) != 2
            or drive[1] != ":"
            or not drive[0].isascii()
            or not drive[0].isalpha()
        ):
            raise ConfigurationError("Invalid local configuration")
    if not path.is_absolute():
        raise ConfigurationError("Invalid local configuration")
    if any(part in (".", "..") for part in path.parts):
        raise ConfigurationError("Invalid local configuration")
    _reject_remote_drive(path)
    _reject_reparse_points(path)
    return path


def _validate_output_path(path: Path, repository_root: Path) -> Path:
    parent = path.parent
    try:
        parent_metadata = os.lstat(parent)
    except OSError:
        raise ConfigurationError("Invalid local configuration") from None
    if not stat.S_ISDIR(parent_metadata.st_mode):
        raise ConfigurationError("Invalid local configuration")
    try:
        output_exists = os.path.lexists(path)
    except OSError:
        raise ConfigurationError("Invalid local configuration") from None
    if output_exists:
        raise ConfigurationError("Invalid local configuration")
    try:
        resolved_parent = parent.resolve(strict=True)
        resolved_repository = repository_root.resolve(strict=True)
    except OSError:
        raise ConfigurationError("Invalid local configuration") from None
    candidate = resolved_parent / path.name
    try:
        candidate.relative_to(resolved_repository)
    except ValueError:
        return candidate
    evidence_directory = resolved_repository / EVIDENCE_DIRECTORY
    if os.path.normcase(str(resolved_parent)) == os.path.normcase(
        str(evidence_directory)
    ):
        return candidate
    raise ConfigurationError("Invalid local configuration")


def _read_bounded(path: Path) -> bytes:
    flags = os.O_RDONLY | getattr(os, "O_BINARY", 0)
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags | nofollow)
        with os.fdopen(descriptor, "rb") as handle:
            metadata = os.fstat(handle.fileno())
            if (
                not stat.S_ISREG(metadata.st_mode)
                or metadata.st_size > _MAX_REPORT_BYTES
            ):
                raise ConfigurationError("Invalid local configuration")
            data = handle.read(_MAX_REPORT_BYTES + 1)
    except ConfigurationError:
        raise
    except (OSError, ValueError):
        raise ConfigurationError("Invalid local configuration") from None
    if len(data) > _MAX_REPORT_BYTES:
        raise ConfigurationError("Invalid local configuration")
    return data


def _pairs_without_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _reject_constant(value: str) -> NoReturn:
    del value
    raise ValueError("non-finite JSON constant")


def _decode_bounded_json(data: bytes) -> dict[str, Any]:
    try:
        text = data.decode("utf-8", errors="strict")
    except UnicodeDecodeError:
        raise ConfigurationError("Invalid local configuration") from None
    try:
        value = json.loads(
            text,
            object_pairs_hook=_pairs_without_duplicates,
            parse_constant=_reject_constant,
        )
    except (ValueError, RecursionError, UnicodeError):
        raise ConfigurationError("Invalid local configuration") from None
    if type(value) is not dict:
        raise ConfigurationError("Invalid local configuration")
    return value


def _nonempty_text(value: Any, *, reject_ok: bool = False) -> str:
    if not isinstance(value, str) or not value or not value.strip():
        raise ConfigurationError("Invalid local configuration")
    if reject_ok and value == "OK":
        raise ConfigurationError("Invalid local configuration")
    if value.startswith("\ufeff") or "\x00" in value:
        raise ConfigurationError("Invalid local configuration")
    return value


def _single_line_text(value: Any, *, reject_ok: bool = False) -> str:
    text = _nonempty_text(value, reject_ok=reject_ok)
    if "\r" in text or "\n" in text:
        raise ConfigurationError("Invalid local configuration")
    return text


def _finite_nonnegative(value: Any) -> bool:
    if type(value) is int:
        return value >= 0
    if type(value) is float:
        return math.isfinite(value) and value >= 0
    return False


def _family_for_code(code: str) -> str:
    try:
        parsed = parse_protocol_code("", (code,))
    except (ElmProtocolError, TypeError):
        raise ConfigurationError("Invalid local configuration") from None
    family = parsed["family"]
    if not isinstance(family, str):
        raise ConfigurationError("Invalid local configuration")
    return family


def _normalise_protocol_name(name: str) -> str:
    normalised = " ".join(name.casefold().split())
    normalised = _AUTO_PREFIX.sub("", normalised, count=1)
    normalised = _HYPHEN_SPACING.sub("-", normalised)
    return " ".join(normalised.split())


def _known_name_family(name: str) -> str | None:
    normalised = _normalise_protocol_name(name)
    kline = any(pattern.search(normalised) for pattern in _KLINE_MARKERS)
    can = any(pattern.search(normalised) for pattern in _CAN_MARKERS)
    if kline and can:
        return "ambiguous"
    if kline:
        return "K-Line"
    if can:
        return "CAN"
    return None


def _parse_protocol(value: Any) -> ProbeProtocol:
    if type(value) is not dict or frozenset(value) != _PROTOCOL_KEYS:
        raise ConfigurationError("Invalid local configuration")
    name = _single_line_text(value["name"], reject_ok=True)
    code = value["code"]
    if (
        not isinstance(code, str)
        or _PROTOCOL_CODE.fullmatch(code) is None
        or type(value["automatic"]) is not bool
    ):
        raise ConfigurationError("Invalid local configuration")
    expected_family = _family_for_code(code)
    family = value["family"]
    if not isinstance(family, str) or family != expected_family:
        raise ConfigurationError("Invalid local configuration")
    named_family = _known_name_family(name)
    if named_family is not None and named_family != expected_family:
        raise ConfigurationError("Invalid local configuration")
    return ProbeProtocol(
        name=name,
        code=code,
        automatic=value["automatic"],
        family=family,
    )


def _parse_steps(value: Any, adapter: str) -> None:
    if type(value) is not list or len(value) != len(_STEP_COMMANDS):
        raise ConfigurationError("Invalid local configuration")
    ati_response: list[str] | None = None
    for expected, step in zip(_STEP_COMMANDS, value, strict=True):
        if type(step) is not dict or frozenset(step) != _STEP_KEYS:
            raise ConfigurationError("Invalid local configuration")
        if step["command"] != expected:
            raise ConfigurationError("Invalid local configuration")
        responses = step["response"]
        if type(responses) is not list or not responses:
            raise ConfigurationError("Invalid local configuration")
        if any(
            not isinstance(line, str)
            or not line.strip()
            or "\r" in line
            or "\n" in line
            for line in responses
        ):
            raise ConfigurationError("Invalid local configuration")
        if not _finite_nonnegative(step["elapsed_ms"]):
            raise ConfigurationError("Invalid local configuration")
        if expected == "ATI":
            ati_response = responses
        elif responses != ["OK"]:
            raise ConfigurationError("Invalid local configuration")
    if ati_response is None or adapter != "\n".join(ati_response):
        raise ConfigurationError("Invalid local configuration")


def _parse_probe_report(data: bytes, *, host: str, port: int) -> ProbeEvidence:
    report = _decode_bounded_json(data)
    if frozenset(report) != _REPORT_KEYS or report["status"] != "ok":
        raise ConfigurationError("Invalid local configuration")
    adapter = _nonempty_text(report["adapter"])
    protocol = _parse_protocol(report["ecu_protocol"])
    _parse_steps(report["steps"], adapter)
    if (
        report["host"] != host
        or type(report["port"]) is not int
        or report["port"] != port
    ):
        raise ConfigurationError("Invalid local configuration")
    return ProbeEvidence(adapter=adapter, protocol=protocol)


def _validate_confirmation(
    operation: Operation, confirm_ssm: str | None, protocol: ProbeProtocol
) -> None:
    if operation is not Operation.SSM_ID:
        if confirm_ssm is not None:
            raise ConfigurationError("Invalid local configuration")
        return
    if confirm_ssm is None or confirm_ssm not in {"can", "kline"}:
        raise ConfigurationError("Invalid local configuration")
    if protocol.code == "6":
        if confirm_ssm != "can":
            raise ConfigurationError("Invalid local configuration")
        return
    if protocol.code in "345":
        if confirm_ssm != "kline":
            raise ConfigurationError("Invalid local configuration")
        return
    raise ConfigurationError("Invalid local configuration")


def parse_arguments(
    argv: Sequence[str], *, repository_root: Path | None = None
) -> HardwareConfig:
    values = list(argv)
    if _wants_help(values):
        raise HelpRequested
    namespace = _parser().parse_args(values)
    if namespace.confirm_read != 1:
        raise ConfigurationError("Invalid local configuration")
    operation = Operation(namespace.operation)
    host = _parse_host(_one_option(namespace.host))
    port = _parse_port(_one_option(namespace.port))
    timeout = _parse_timeout(
        None if namespace.timeout is None else _one_option(namespace.timeout)
    )
    confirm_ssm: str | None = None
    if namespace.confirm_ssm is not None:
        confirm_ssm = _one_option(namespace.confirm_ssm)
        if confirm_ssm not in {"can", "kline"}:
            raise ConfigurationError("Invalid local configuration")

    probe_path = _validate_local_path(_one_option(namespace.probe_report))
    output_path = _validate_local_path(_one_option(namespace.output))
    root = (
        repository_root if repository_root is not None else _default_repository_root()
    )
    candidate_output = _validate_output_path(output_path, root)

    try:
        metadata = os.lstat(probe_path)
    except OSError:
        raise ConfigurationError("Invalid local configuration") from None
    if not stat.S_ISREG(metadata.st_mode):
        raise ConfigurationError("Invalid local configuration")
    try:
        resolved_probe = probe_path.resolve(strict=True)
    except OSError:
        raise ConfigurationError("Invalid local configuration") from None
    if os.path.normcase(str(resolved_probe)) == os.path.normcase(str(candidate_output)):
        raise ConfigurationError("Invalid local configuration")

    data = _read_bounded(probe_path)
    evidence = _parse_probe_report(data, host=host, port=port)
    _validate_confirmation(operation, confirm_ssm, evidence.protocol)
    return HardwareConfig(
        operation=operation,
        host=host,
        port=port,
        timeout=timeout,
        probe=evidence,
        output=candidate_output,
        confirm_ssm=confirm_ssm,
    )
