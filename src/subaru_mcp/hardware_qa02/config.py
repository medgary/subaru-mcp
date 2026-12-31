"""Strict local configuration and evidence validation for Hardware QA-02."""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import stat
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NoReturn

from subaru_mcp.hardware.config import (
    ConfigurationError,
    HelpRequested,
    ProbeEvidence,
    ProbeProtocol,
    _decode_bounded_json,
    _default_repository_root,
    _finite_nonnegative,
    _one_option,
    _parse_host,
    _parse_port,
    _parse_probe_report,
    _parse_timeout,
    _read_bounded,
    _validate_local_path,
    _validate_output_path,
)
from subaru_mcp.hardware_qa02.catalog import (
    TRUSTED_BY_ID,
    registry_for_ids,
    validate_definition_set,
)
from subaru_mcp.hardware_qa02.profiles import PROFILE_BY_OPERATION, Operation, Profile
from subaru_mcp.registry.capability import CapabilityStatus
from subaru_mcp.registry.ssm_resolver import resolve_ssm
from subaru_mcp.ssm.codec import EcuIdentity
from subaru_mcp.ssm.policy import SsmReadPolicy

_SHA256 = re.compile(r"[0-9a-fA-F]{64}")
_LOWER_HEX_32 = re.compile(r"[0-9a-f]{32}")
_LOWER_HEX_6 = re.compile(r"[0-9a-f]{6}")
_LOWER_HEX_10 = re.compile(r"[0-9a-f]{10}")
_LOWER_HEX_192 = re.compile(r"[0-9a-f]{192}")
_UTC = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]{1,6})?Z"
)
_REPORT_KEYS = frozenset(
    {
        "schema_version",
        "run_id",
        "operation",
        "started_utc",
        "ended_utc",
        "elapsed_ms",
        "status",
        "last_phase",
        "protocol",
        "steps",
        "obd",
        "ssm",
        "error_code",
        "cleanup_error",
    }
)
_STEP_KEYS = frozenset(
    {"phase", "command", "status", "error_code", "completed_utc", "elapsed_ms"}
)
_SSM_KEYS = frozenset(
    {
        "transport",
        "ssm_id",
        "rom_id",
        "capabilities",
        "capabilities_length",
        "measured_utc",
        "elapsed_ms",
    }
)
_EXPECTED_STEPS = (
    ("ATI", "ATI"),
    ("ATE0", "ATE0"),
    ("ATL0", "ATL0"),
    ("ATS0", "ATS0"),
    ("ssm_initialize", None),
)

__all__ = [
    "ConfigurationError",
    "HardwareQa02Config",
    "HelpRequested",
    "ReferenceReport",
    "parse_arguments",
    "parse_reference_report",
    "render_help",
]


class _SafeArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        del message
        raise ConfigurationError("Invalid local configuration")


def _parser() -> argparse.ArgumentParser:
    parser = _SafeArgumentParser(
        prog="python -m subaru_mcp.hardware_qa02",
        description=(
            "Read-only Hardware QA-02 SSM2 CAN sampling CLI. "
            "Use only after the owner-approved HW-07..HW-11 admission."
        ),
        epilog=(
            "Stages: HW-07 roughness-4; HW-08 roughness-all; HW-09 context; "
            "HW-10 timing; HW-11 idle. A separate --confirm-idle is required "
            "only for HW-11. This program never starts the engine and never "
            "writes to the ECU."
        ),
        add_help=False,
        allow_abbrev=False,
    )
    parser.add_argument(
        "operation",
        choices=("roughness-4", "roughness-all", "context", "timing", "idle"),
        help="fixed HW-07..HW-11 operation",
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
        help="local successful B.json of the current probe run",
    )
    parser.add_argument(
        "--identity-report",
        action="append",
        required=True,
        metavar="PATH",
        help="accepted private hardware-qa/1 ssm-id.json",
    )
    parser.add_argument(
        "--identity-sha256",
        action="append",
        required=True,
        metavar="HEX",
        help="expected SHA-256 of the identity-report raw bytes",
    )
    parser.add_argument(
        "--output",
        action="append",
        required=True,
        metavar="PATH",
        help="new absolute JSON path outside the repository, or in qa-evidence inside it",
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
        help="explicit confirmation for this single read plan",
    )
    parser.add_argument(
        "--confirm-ssm",
        action="append",
        required=True,
        metavar="CAN",
        help="required SSM confirmation; only can is accepted",
    )
    parser.add_argument(
        "--confirm-stage",
        action="append",
        required=True,
        metavar="HW-xx",
        help="required HW-07..HW-11 stage matching the operation",
    )
    parser.add_argument(
        "--confirm-idle",
        action="count",
        default=0,
        help="separate owner confirmation for HW-11 only",
    )
    return parser


def render_help() -> str:
    return _parser().format_help()


def _parse_utc(value: Any) -> datetime:
    if not isinstance(value, str) or _UTC.fullmatch(value) is None:
        raise ConfigurationError("Invalid local configuration")
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        raise ConfigurationError("Invalid local configuration") from None
    if moment.tzinfo is None or moment.utcoffset() != UTC.utcoffset(moment):
        raise ConfigurationError("Invalid local configuration")
    return moment


def _exact_keys(value: Any, keys: frozenset[str]) -> dict[str, Any]:
    if type(value) is not dict or frozenset(value) != keys:
        raise ConfigurationError("Invalid local configuration")
    return value


def _non_negative_number(value: Any) -> None:
    if not _finite_nonnegative(value):
        raise ConfigurationError("Invalid local configuration")


@dataclass(frozen=True)
class ReferenceReport:
    identity: EcuIdentity
    protocol: ProbeProtocol
    run_id: str
    sha256: str


@dataclass(frozen=True)
class HardwareQa02Config:
    operation: Operation
    profile: Profile
    host: str
    port: int
    timeout: float
    probe: ProbeEvidence
    reference: ReferenceReport
    policy: SsmReadPolicy
    output: Path

    @property
    def stage(self) -> str:
        return self.profile.stage


def parse_reference_report(
    data: bytes,
    *,
    probe_protocol: ProbeProtocol,
    sha256: str,
) -> ReferenceReport:
    """Validate a successful hardware-qa/1 ssm-id report without repairing it."""
    report = _exact_keys(_decode_bounded_json(data), _REPORT_KEYS)
    if (
        report["schema_version"] != "hardware-qa/1"
        or report["operation"] != "ssm-id"
        or report["status"] != "ok"
        or report["last_phase"] != "complete"
        or report["error_code"] is not None
        or report["cleanup_error"] is not None
        or report["obd"] is not None
        or type(report["run_id"]) is not str
        or _LOWER_HEX_32.fullmatch(report["run_id"]) is None
    ):
        raise ConfigurationError("Invalid local configuration")
    started = _parse_utc(report["started_utc"])
    ended = _parse_utc(report["ended_utc"])
    if ended < started:
        raise ConfigurationError("Invalid local configuration")
    _non_negative_number(report["elapsed_ms"])

    protocol = report["protocol"]
    if type(protocol) is not dict or frozenset(protocol) != {"probe", "confirmed"}:
        raise ConfigurationError("Invalid local configuration")
    if protocol["confirmed"] is not None:
        raise ConfigurationError("Invalid local configuration")
    probe = _exact_keys(protocol["probe"], frozenset({"code", "automatic", "family"}))
    if (
        probe["code"] != "6"
        or type(probe["automatic"]) is not bool
        or probe["family"] != "CAN"
        or probe["code"] != probe_protocol.code
        or probe["automatic"] != probe_protocol.automatic
        or probe["family"] != probe_protocol.family
    ):
        raise ConfigurationError("Invalid local configuration")

    steps = report["steps"]
    if type(steps) is not list or len(steps) != len(_EXPECTED_STEPS):
        raise ConfigurationError("Invalid local configuration")
    for expected, raw_step in zip(_EXPECTED_STEPS, steps, strict=True):
        step = _exact_keys(raw_step, _STEP_KEYS)
        phase, command = expected
        if (
            step["phase"] != phase
            or step["command"] != command
            or step["status"] != "ok"
            or step["error_code"] is not None
        ):
            raise ConfigurationError("Invalid local configuration")
        _parse_utc(step["completed_utc"])
        _non_negative_number(step["elapsed_ms"])

    ssm = _exact_keys(report["ssm"], _SSM_KEYS)
    if (
        ssm["transport"] != "can"
        or type(ssm["ssm_id"]) is not str
        or _LOWER_HEX_6.fullmatch(ssm["ssm_id"]) is None
        or type(ssm["rom_id"]) is not str
        or _LOWER_HEX_10.fullmatch(ssm["rom_id"]) is None
        or type(ssm["capabilities"]) is not str
        or _LOWER_HEX_192.fullmatch(ssm["capabilities"]) is None
        or type(ssm["capabilities_length"]) is not int
        or ssm["capabilities_length"] != 96
    ):
        raise ConfigurationError("Invalid local configuration")
    _parse_utc(ssm["measured_utc"])
    _non_negative_number(ssm["elapsed_ms"])
    identity = EcuIdentity(
        bytes.fromhex(ssm["ssm_id"]),
        bytes.fromhex(ssm["rom_id"]),
        bytes.fromhex(ssm["capabilities"]),
    )
    if not isinstance(sha256, str) or _SHA256.fullmatch(sha256) is None:
        raise ConfigurationError("Invalid local configuration")
    return ReferenceReport(
        identity=identity,
        protocol=probe_protocol,
        run_id=report["run_id"],
        sha256=sha256.lower(),
    )


def _outside_repository(path: Path, repository_root: Path) -> None:
    try:
        resolved = path.resolve(strict=True)
        root = repository_root.resolve(strict=True)
    except OSError:
        raise ConfigurationError("Invalid local configuration") from None
    resolved_text = os.path.normcase(str(resolved))
    root_text = os.path.normcase(str(root)).rstrip("\\/")
    separator = os.sep
    if resolved_text == root_text or resolved_text.startswith(root_text + separator):
        raise ConfigurationError("Invalid local configuration")


def _regular_input(path: Path, repository_root: Path) -> None:
    try:
        metadata = os.lstat(path)
    except OSError:
        raise ConfigurationError("Invalid local configuration") from None
    if not stat.S_ISREG(metadata.st_mode):
        raise ConfigurationError("Invalid local configuration")
    _outside_repository(path, repository_root)


def _is_help_request(argv: Sequence[str]) -> bool:
    if len(argv) == 1 and argv[0] in ("-h", "--help"):
        return True
    if any(value in ("-h", "--help") for value in argv):
        raise ConfigurationError("Invalid local configuration")
    return False


def _validate_reference_support(profile: Profile, identity: EcuIdentity) -> None:
    registry_for_ids(profile.ids)
    for identifier in profile.ids:
        definition = TRUSTED_BY_ID[identifier]
        validate_definition_set((definition,))
        if resolve_ssm(definition, identity).status is not CapabilityStatus.SUPPORTED:
            raise ConfigurationError("Invalid local configuration")


def parse_arguments(
    argv: Sequence[str],
    *,
    repository_root: Path | None = None,
) -> HardwareQa02Config:
    values = list(argv)
    if _is_help_request(values):
        raise HelpRequested
    namespace = _parser().parse_args(values)
    if namespace.help or namespace.confirm_read != 1:
        raise ConfigurationError("Invalid local configuration")

    operation = Operation(namespace.operation)
    profile = PROFILE_BY_OPERATION.get(operation)
    if profile is None:
        raise ConfigurationError("Invalid local configuration")
    if namespace.confirm_idle != (1 if profile.engine_state == "idle" else 0):
        raise ConfigurationError("Invalid local configuration")
    confirm_ssm = _one_option(namespace.confirm_ssm)
    if confirm_ssm != "can":
        raise ConfigurationError("Invalid local configuration")
    confirm_stage = _one_option(namespace.confirm_stage)
    if confirm_stage != profile.stage:
        raise ConfigurationError("Invalid local configuration")
    identity_sha = _one_option(namespace.identity_sha256)
    if _SHA256.fullmatch(identity_sha) is None:
        raise ConfigurationError("Invalid local configuration")

    host = _parse_host(_one_option(namespace.host))
    port = _parse_port(_one_option(namespace.port))
    timeout = _parse_timeout(
        None if namespace.timeout is None else _one_option(namespace.timeout)
    )
    probe_path = _validate_local_path(_one_option(namespace.probe_report))
    identity_path = _validate_local_path(_one_option(namespace.identity_report))
    output_raw = _validate_local_path(_one_option(namespace.output))
    root = (
        repository_root if repository_root is not None else _default_repository_root()
    )
    if not isinstance(root, Path):
        raise ConfigurationError("Invalid local configuration")
    output = _validate_output_path(output_raw, root)

    _regular_input(probe_path, root)
    _regular_input(identity_path, root)
    try:
        if os.path.samefile(probe_path, identity_path):
            raise ConfigurationError("Invalid local configuration")
    except ConfigurationError:
        raise
    except OSError:
        raise ConfigurationError("Invalid local configuration") from None

    probe_data = _read_bounded(probe_path)
    identity_data = _read_bounded(identity_path)
    actual_hash = hashlib.sha256(identity_data).hexdigest()
    if actual_hash != identity_sha.lower():
        raise ConfigurationError("Invalid local configuration")

    probe = _parse_probe_report(probe_data, host=host, port=port)
    if probe.protocol.code != "6" or probe.protocol.family != "CAN":
        raise ConfigurationError("Invalid local configuration")
    reference = parse_reference_report(
        identity_data,
        probe_protocol=probe.protocol,
        sha256=actual_hash,
    )
    _validate_reference_support(profile, reference.identity)
    registry = registry_for_ids(profile.ids)
    policy = SsmReadPolicy(
        registry=registry,
        ssm_id=reference.identity.ssm_id,
        rom_id=reference.identity.rom_id,
    )
    return HardwareQa02Config(
        operation=operation,
        profile=profile,
        host=host,
        port=port,
        timeout=timeout,
        probe=probe,
        reference=reference,
        policy=policy,
        output=output,
    )
