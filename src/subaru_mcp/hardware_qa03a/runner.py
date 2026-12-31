"""One manual segmented SSM2 group read, reported without raw identifiers."""

from __future__ import annotations

import asyncio
import hashlib
from datetime import UTC, datetime
from time import perf_counter
from typing import Any

from subaru_mcp.elm.driver import ElmDriver
from subaru_mcp.hardware_qa03a.config import SegmentedConfig
from subaru_mcp.ssm.can import SsmCanTransport
from subaru_mcp.ssm.codec import decode_init
from subaru_mcp.ssm.segmented import SegmentedGroupRead, SegmentedResult
from subaru_mcp.ssm.transport import SsmElmSession
from subaru_mcp.transport.tcp import TcpTransport

SCHEMA = "qa03a/v1"
STATUS_ERROR = "error"
STATUS_OK = "ok"


def new_report(config: SegmentedConfig) -> dict[str, Any]:
    return {
        "schema": SCHEMA,
        "stage": "segmented-group-read",
        "started_utc": None,
        "ended_utc": None,
        "elapsed_ms": None,
        "status": None,
        "error_code": None,
        "identity": None,
        "addresses": [f"0x{address:06X}" for address in config.addresses],
        "frames_sent": None,
        "flow_control": None,
        "latency_ms": None,
        "values": None,
    }


def _now() -> datetime:
    return datetime.now(UTC)


def _elapsed_ms(started: datetime) -> float:
    return round((_now() - started).total_seconds() * 1000.0, 1)


def _fail(report: dict[str, Any], started: datetime, code: str) -> dict[str, Any]:
    report["status"] = STATUS_ERROR
    report["error_code"] = code
    report["ended_utc"] = _now().isoformat()
    report["elapsed_ms"] = _elapsed_ms(started)
    return report


def _fill(report: dict[str, Any], result: SegmentedResult) -> None:
    report["status"] = result.status.value
    report["frames_sent"] = result.frames_sent
    report["latency_ms"] = (
        None if result.latency_ms is None else round(result.latency_ms, 1)
    )
    flow = result.flow_control
    report["flow_control"] = (
        None
        if flow is None
        else {
            "status": flow.status.name.lower(),
            "block_size": flow.block_size,
            "separation_time": flow.separation_time,
        }
    )
    report["values"] = [f"0x{value:02X}" for value in result.values]


def _identity(body: bytes) -> dict[str, Any]:
    identity = decode_init(body, is_can=True)
    return {
        "length": len(body),
        "sha256_16": hashlib.sha256(body).hexdigest()[:16],
        "reported_ssm_id_length": len(identity.ssm_id),
    }


async def run(config: SegmentedConfig, transport: TcpTransport) -> dict[str, Any]:
    report = new_report(config)
    started = _now()
    started_at = perf_counter()
    report["started_utc"] = started.isoformat()
    try:
        await transport.connect()
    except (Exception, asyncio.CancelledError):  # noqa: BLE001 - fixed code
        return _fail(report, started, "connect_failed")

    driver = ElmDriver(transport, timeout=config.timeout)
    try:
        if await driver.command("ATE0") != ("OK",):
            return _fail(report, started, "adapter_not_ok")
    except (Exception, asyncio.CancelledError):  # noqa: BLE001 - fixed code
        return _fail(report, started, "adapter_not_ok")

    session = SsmElmSession(driver)
    can = SsmCanTransport(session)
    try:
        try:
            report["identity"] = _identity(await can.initialize())
        except (Exception, asyncio.CancelledError):  # noqa: BLE001 - fixed code
            return _fail(report, started, "identity_failed")
        try:
            result = await SegmentedGroupRead(session, config.addresses).read()
        except (Exception, asyncio.CancelledError):  # noqa: BLE001 - fixed code
            return _fail(report, started, "framing_failed")
        _fill(report, result)
    finally:
        try:
            await can.close()
        except (Exception, asyncio.CancelledError) as error:  # noqa: BLE001
            report.setdefault("notes", []).append(type(error).__name__)
    report["ended_utc"] = _now().isoformat()
    report["elapsed_ms"] = round(((perf_counter() - started_at) * 1000.0), 1)
    return report


def status_ok(report: dict[str, Any]) -> bool:
    return bool(report["status"] == STATUS_OK)
