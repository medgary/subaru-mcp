"""Strict hardware-qa/2 report construction and safe error vocabulary."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

from subaru_mcp.elm.driver import (
    ElmCommandRejected,
    ElmError,
    ElmProtocolError,
    ElmResponseError,
)
from subaru_mcp.exceptions import (
    TransportDisconnected,
    TransportError,
    TransportTimeout,
)
from subaru_mcp.hardware_qa02.catalog import TRUSTED_BY_ID
from subaru_mcp.hardware_qa02.clock import Clock
from subaru_mcp.hardware_qa02.profiles import Profile, sample_positions
from subaru_mcp.hardware_qa02.stats import build_summary
from subaru_mcp.registry.mapping import RomRaiderMappingError
from subaru_mcp.ssm.client import SsmClientError
from subaru_mcp.ssm.codec import SsmCodecError

if TYPE_CHECKING:
    from subaru_mcp.hardware_qa02.config import HardwareQa02Config

SCHEMA_VERSION = "hardware-qa/2"
DEADLINE_SECONDS = 60
PLAN_COUNT_FIELDS = ("planned", "attempted", "succeeded", "failed", "not_attempted")


def pending_samples(profile: Profile) -> list[dict[str, Any]]:
    samples: list[dict[str, Any]] = []
    for seq, cycle, identifier in sample_positions(profile):
        samples.append(
            {
                "seq": seq,
                "cycle": cycle,
                "id": identifier,
                "unit": TRUSTED_BY_ID[identifier].unit,
                "status": "not_attempted",
                "raw_u8": None,
                "value": None,
                "started_utc": None,
                "measured_utc": None,
                "start_offset_ms": None,
                "end_offset_ms": None,
                "elapsed_ms": None,
                "error_code": None,
            }
        )
    return samples


def new_report(
    config: HardwareQa02Config, *, clock: Clock
) -> tuple[dict[str, Any], float]:
    started = clock.monotonic()
    profile = config.profile
    samples = pending_samples(profile)
    report: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "run_id": uuid.uuid4().hex,
        "stage": profile.stage,
        "operation": profile.operation.value,
        "engine_state": profile.engine_state,
        "started_utc": clock.utc_now(),
        "ended_utc": None,
        "elapsed_ms": 0.0,
        "status": "error",
        "last_phase": "connect",
        "error_code": None,
        "cleanup_error": None,
        "checks": {
            "adapter_match": None,
            "ssm_id_match": None,
            "rom_id_match": None,
            "capabilities_match": None,
            "plan_authorized": None,
        },
        "plan": {
            "ids": list(profile.ids),
            "cycles": profile.cycles,
            "interval_ms": profile.interval_ms,
            "planned_count": profile.planned_count,
            "deadline_s": DEADLINE_SECONDS,
            "timeout_s": float(config.timeout),
        },
        "samples": samples,
        "summary": build_summary(samples, profile.ids, 0.0),
    }
    return report, started


def finalize_report(
    report: dict[str, Any],
    *,
    clock: Clock,
    started_monotonic: float,
    ended_monotonic: float,
) -> dict[str, Any]:
    elapsed = max(0.0, (ended_monotonic - started_monotonic) * 1000.0)
    report["ended_utc"] = clock.utc_now()
    report["elapsed_ms"] = elapsed
    report["summary"] = build_summary(
        report["samples"],
        report["plan"]["ids"],
        elapsed,
    )
    return report


def has_success(report: dict[str, Any]) -> bool:
    return any(sample["status"] == "ok" for sample in report["samples"])


def mark_failure(report: dict[str, Any], *, phase: str, error_code: str) -> None:
    report["last_phase"] = phase
    if report["error_code"] is None:
        report["error_code"] = error_code
    report["status"] = "partial" if has_success(report) else "error"


def safe_error_code(error: BaseException, *, phase: str) -> str:
    if isinstance(error, PermissionError):
        return "permission_denied"
    if isinstance(error, (TimeoutError, TransportTimeout)):
        return "timeout"
    if isinstance(error, TransportDisconnected):
        return "disconnected"
    if isinstance(error, TransportError):
        return "transport_error"
    if isinstance(error, ElmResponseError):
        if str(error) == "NO DATA":
            return "no_data"
        return "response_error"
    if isinstance(error, ElmCommandRejected):
        if phase in ("authorize", "read", "convert"):
            return "permission_denied"
        return "command_rejected"
    if isinstance(error, ElmProtocolError):
        if phase in ("read", "convert"):
            return "invalid_reading"
        return "protocol_error"
    if isinstance(error, ElmError):
        return "adapter_error"
    if isinstance(error, SsmClientError):
        if phase in ("authorize", "identity_check"):
            return "permission_denied"
        return "protocol_error"
    if isinstance(error, SsmCodecError):
        if phase in ("read", "convert"):
            return "invalid_reading"
        return "protocol_error"
    if isinstance(error, RomRaiderMappingError):
        return "conversion_error"
    if isinstance(error, ValueError) and phase == "convert":
        return "conversion_error"
    if isinstance(error, OSError):
        return "io_error"
    return "internal_error"
