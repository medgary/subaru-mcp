"""Read-only SSM2 identity branch."""

from __future__ import annotations

import asyncio
from time import perf_counter
from typing import Any

from subaru_mcp.elm.driver import ElmDriver
from subaru_mcp.hardware.config import HardwareConfig, ProbeProtocol
from subaru_mcp.hardware.report import (
    elapsed_ms,
    fail,
    record_step,
    safe_error_code,
    utc_now,
)
from subaru_mcp.ssm.client import SsmClient
from subaru_mcp.ssm.codec import EcuIdentity
from subaru_mcp.ssm.factory import create_ssm_transport


def new_ssm_section(confirm_ssm: str | None) -> dict[str, Any]:
    return {
        "transport": confirm_ssm,
        "ssm_id": None,
        "rom_id": None,
        "capabilities": None,
        "capabilities_length": None,
        "measured_utc": None,
        "elapsed_ms": None,
    }


def build_ssm_client(driver: ElmDriver, protocol: ProbeProtocol) -> SsmClient:
    selected = create_ssm_transport(
        driver,
        {
            "code": protocol.code,
            "automatic": protocol.automatic,
            "family": protocol.family,
        },
        policy=None,
    )
    return SsmClient(selected)


def _validated_identity(identity: EcuIdentity) -> EcuIdentity:
    if (
        not isinstance(identity, EcuIdentity)
        or type(identity.ssm_id) is not bytes
        or len(identity.ssm_id) != 3
        or type(identity.rom_id) is not bytes
        or len(identity.rom_id) != 5
        or type(identity.capabilities) is not bytes
    ):
        raise ValueError("Invalid SSM identity")
    return identity


async def run_ssm(
    config: HardwareConfig,
    client: SsmClient,
    report: dict[str, Any],
) -> None:
    report["last_phase"] = "ssm_initialize"
    started = perf_counter()
    try:
        identity = _validated_identity(await client.initialize())
    except asyncio.CancelledError:
        record_step(
            report,
            "ssm_initialize",
            command=None,
            started=started,
            error_code="operation_timeout",
        )
        fail(
            report,
            status="error",
            phase="ssm_initialize",
            error_code="operation_timeout",
        )
        raise
    except Exception as error:  # noqa: BLE001 - map every identity failure safely
        code = safe_error_code(error)
        record_step(
            report,
            "ssm_initialize",
            command=None,
            started=started,
            error_code=code,
        )
        fail(
            report,
            status="error",
            phase="ssm_initialize",
            error_code=code,
        )
        return

    elapsed = elapsed_ms(started)
    measured = utc_now()
    section = report["ssm"]
    section.update(
        {
            "transport": config.confirm_ssm,
            "ssm_id": identity.ssm_id.hex(),
            "rom_id": identity.rom_id.hex(),
            "capabilities": identity.capabilities.hex(),
            "capabilities_length": len(identity.capabilities),
            "measured_utc": measured,
            "elapsed_ms": elapsed,
        }
    )
    record_step(
        report,
        "ssm_initialize",
        command=None,
        started=started,
    )
    report["status"] = "ok"
    report["error_code"] = None
    report["last_phase"] = "complete"
