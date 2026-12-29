"""Hardware QA report schema and safe error vocabulary."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from time import perf_counter
from typing import Any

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
from subaru_mcp.hardware.config import HardwareConfig, ProbeProtocol

SCHEMA_VERSION = "hardware-qa/1"


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")


def elapsed_ms(started: float) -> float:
    return max(0.0, (perf_counter() - started) * 1000.0)


def protocol_summary(protocol: ProbeProtocol) -> dict[str, Any]:
    return {
        "code": protocol.code,
        "automatic": protocol.automatic,
        "family": protocol.family,
    }


def new_report(config: HardwareConfig) -> tuple[dict[str, Any], float]:
    started = perf_counter()
    report: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "run_id": uuid.uuid4().hex,
        "operation": config.operation.value,
        "started_utc": utc_now(),
        "ended_utc": None,
        "elapsed_ms": 0.0,
        "status": "error",
        "last_phase": "connect",
        "protocol": {
            "probe": protocol_summary(config.probe.protocol),
            "confirmed": None,
        },
        "steps": [],
        "obd": None,
        "ssm": None,
        "error_code": None,
        "cleanup_error": None,
    }
    return report, started


def record_step(
    report: dict[str, Any],
    phase: str,
    *,
    command: str | None,
    started: float,
    error_code: str | None = None,
) -> None:
    step: dict[str, Any] = {
        "phase": phase,
        "command": command,
        "status": "ok" if error_code is None else "error",
        "error_code": error_code,
        "completed_utc": utc_now(),
        "elapsed_ms": elapsed_ms(started),
    }
    report["steps"].append(step)


def fail(
    report: dict[str, Any],
    *,
    status: str,
    phase: str,
    error_code: str,
    overwrite: bool = False,
) -> None:
    report["status"] = status
    report["last_phase"] = phase
    if overwrite or report["error_code"] is None:
        report["error_code"] = error_code


def safe_error_code(error: BaseException) -> str:
    if isinstance(error, (TimeoutError, TransportTimeout)):
        return "timeout"
    if isinstance(error, TransportDisconnected):
        return "disconnected"
    if isinstance(error, TransportError):
        return "transport_error"
    if isinstance(error, ElmResponseError):
        return "response_error"
    if isinstance(error, ElmProtocolError):
        return "protocol_error"
    if isinstance(error, ElmCommandRejected):
        return "command_rejected"
    if isinstance(error, ElmError):
        return "adapter_error"
    if isinstance(error, OSError):
        return "io_error"
    return "internal_error"


def finalize_report(report: dict[str, Any], started: float) -> dict[str, Any]:
    report["ended_utc"] = utc_now()
    report["elapsed_ms"] = elapsed_ms(started)
    return report
