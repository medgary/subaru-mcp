"""Synthetic loopback helpers for Hardware QA-02 CLI integration tests."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, NamedTuple

from hardware_cli_helpers import (
    DEFAULT_ADAPTER,
    can_response,
    external_tempdir,
    ok,
    prompt_line,
    run_module,
)

from subaru_mcp.hardware_qa02.profiles import Operation
from subaru_mcp.ssm.codec import EcuIdentity

SSM_ID = bytes.fromhex("a1b2c3")
ROM_ID = bytes.fromhex("0011223344")
RUN_ID = "0123456789abcdef0123456789abcdef"
READ_VALUES = {
    0x0000D9: 0x00,
    0x0000CE: 0x01,
    0x0000CF: 0x7F,
    0x0000D8: 0x80,
    0x000007: 0x80,
    0x000008: 0x80,
    0x000009: 0x80,
    0x00000A: 0xFF,
}


class ExpectedProfile(NamedTuple):
    stage: str
    engine_state: str
    ids: tuple[str, ...]
    cycles: int
    interval_ms: int
    planned_count: int


# Independent wire fixtures from Hardware QA-02 SDD sections 3 and 4.
ROUGHNESS = ("p70", "p63", "p64", "p69")
CONTEXT = ("p1", "p2", "p3", "p4")
EXPECTED_PROFILES = {
    "roughness-4": ExpectedProfile("HW-07", "off", ("p70",), 1, 0, 1),
    "roughness-all": ExpectedProfile("HW-08", "off", ROUGHNESS, 1, 250, 4),
    "context": ExpectedProfile("HW-09", "off", CONTEXT, 1, 250, 4),
    "timing": ExpectedProfile("HW-10", "off", ROUGHNESS, 5, 250, 20),
    "idle": ExpectedProfile("HW-11", "idle", ROUGHNESS + CONTEXT, 3, 500, 24),
}
EXPECTED_FIELDS = {
    "p70": (0xD9, "misfire count"),
    "p63": (0xCE, "misfire count"),
    "p64": (0xCF, "misfire count"),
    "p69": (0xD8, "misfire count"),
    "p1": (0x07, "%"),
    "p2": (0x08, "C"),
    "p3": (0x09, "%"),
    "p4": (0x0A, "%"),
}


def synthetic_capabilities() -> bytes:
    values = bytearray(96)
    values[0] |= 0xF0
    values[47] |= 0xF0
    return bytes(values)


def synthetic_identity() -> EcuIdentity:
    return EcuIdentity(SSM_ID, ROM_ID, synthetic_capabilities())


def identity_report(
    *,
    identity: EcuIdentity | None = None,
    protocol: dict[str, Any] | None = None,
    run_id: str = RUN_ID,
) -> dict[str, Any]:
    chosen = synthetic_identity() if identity is None else identity
    probe = (
        {"code": "6", "automatic": True, "family": "CAN"}
        if protocol is None
        else dict(protocol)
    )
    return {
        "schema_version": "hardware-qa/1",
        "run_id": run_id,
        "operation": "ssm-id",
        "started_utc": "2026-01-01T00:00:00.000000Z",
        "ended_utc": "2026-01-01T00:00:01.000000Z",
        "elapsed_ms": 1000.0,
        "status": "ok",
        "last_phase": "complete",
        "protocol": {"probe": probe, "confirmed": None},
        "steps": [
            {
                "phase": "ATI",
                "command": "ATI",
                "status": "ok",
                "error_code": None,
                "completed_utc": "2026-01-01T00:00:00.100000Z",
                "elapsed_ms": 10.0,
            },
            {
                "phase": "ATE0",
                "command": "ATE0",
                "status": "ok",
                "error_code": None,
                "completed_utc": "2026-01-01T00:00:00.200000Z",
                "elapsed_ms": 10.0,
            },
            {
                "phase": "ATL0",
                "command": "ATL0",
                "status": "ok",
                "error_code": None,
                "completed_utc": "2026-01-01T00:00:00.300000Z",
                "elapsed_ms": 10.0,
            },
            {
                "phase": "ATS0",
                "command": "ATS0",
                "status": "ok",
                "error_code": None,
                "completed_utc": "2026-01-01T00:00:00.400000Z",
                "elapsed_ms": 10.0,
            },
            {
                "phase": "ssm_initialize",
                "command": None,
                "status": "ok",
                "error_code": None,
                "completed_utc": "2026-01-01T00:00:00.900000Z",
                "elapsed_ms": 50.0,
            },
        ],
        "obd": None,
        "ssm": {
            "transport": "can",
            "ssm_id": chosen.ssm_id.hex(),
            "rom_id": chosen.rom_id.hex(),
            "capabilities": chosen.capabilities.hex(),
            "capabilities_length": 96,
            "measured_utc": "2026-01-01T00:00:00.800000Z",
            "elapsed_ms": 40.0,
        },
        "error_code": None,
        "cleanup_error": None,
    }


def write_identity(
    directory: Path,
    *,
    name: str = "ssm-id.json",
    report: dict[str, Any] | None = None,
) -> Path:
    path = directory / name
    path.write_text(
        json.dumps(identity_report() if report is None else report),
        encoding="utf-8",
    )
    return path


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest().upper()


def ssm_script(
    *,
    identity: EcuIdentity | None = None,
    reads: dict[int, int] | None = None,
    adapter: str = DEFAULT_ADAPTER,
) -> dict[str, bytes]:
    chosen = synthetic_identity() if identity is None else identity
    script: dict[str, bytes] = {
        "ATI": prompt_line(adapter),
        "ATE0": ok(),
        "ATL0": ok(),
        "ATS0": ok(),
        "ATSP6": ok(),
        "ATCAF1": ok(),
        "ATH0": ok(),
        "ATSH7E0": ok(),
        "ATCRA7E8": ok(),
        "AA": can_response(
            b"\xea" + chosen.ssm_id + chosen.rom_id + chosen.capabilities
        ),
    }
    chosen_reads = READ_VALUES if reads is None else reads
    for address in READ_VALUES:
        raw = chosen_reads.get(address, 0x00)
        script[f"A800{address:06X}"] = prompt_line(f"E8 {raw:02X}")
    return script


def expected_commands(operation: Operation) -> list[str]:
    profile = EXPECTED_PROFILES[operation.value]
    return [
        "ATI",
        "ATE0",
        "ATL0",
        "ATS0",
        "ATSP6",
        "ATCAF1",
        "ATH0",
        "ATSH7E0",
        "ATCRA7E8",
        "AA",
        *(
            f"A800{EXPECTED_FIELDS[identifier][0]:06X}"
            for identifier in profile.ids * profile.cycles
        ),
    ]


def qa02_args(
    operation: Operation,
    *,
    port: int,
    probe_report: Path,
    identity_report: Path,
    identity_sha256: str,
    output: Path,
    stage: str | None = None,
    host: str = "127.0.0.1",
    confirm_read: bool = True,
    confirm_ssm: str | None = "can",
    confirm_stage: bool = True,
    confirm_idle: bool | None = None,
    timeout: str | None = "5",
) -> list[str]:
    profile = EXPECTED_PROFILES[operation.value]
    chosen_stage = profile.stage if stage is None else stage
    arguments = [
        operation.value,
        "--host",
        host,
        "--port",
        str(port),
        "--probe-report",
        str(probe_report),
        "--identity-report",
        str(identity_report),
        "--identity-sha256",
        identity_sha256,
        "--output",
        str(output),
    ]
    if timeout is not None:
        arguments += ["--timeout", timeout]
    if confirm_read:
        arguments.append("--confirm-read")
    if confirm_ssm is not None:
        arguments += ["--confirm-ssm", confirm_ssm]
    if confirm_stage:
        arguments += ["--confirm-stage", chosen_stage]
    add_idle = profile.engine_state == "idle" if confirm_idle is None else confirm_idle
    if add_idle:
        arguments.append("--confirm-idle")
    return arguments


async def run_qa02(
    args: list[str],
    *,
    timeout: float = 20.0,
) -> Any:
    return await run_module("subaru_mcp.hardware_qa02", args, timeout=timeout)


def read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


__all__ = [
    "DEFAULT_ADAPTER",
    "EXPECTED_FIELDS",
    "EXPECTED_PROFILES",
    "READ_VALUES",
    "ROM_ID",
    "RUN_ID",
    "SSM_ID",
    "expected_commands",
    "external_tempdir",
    "identity_report",
    "qa02_args",
    "read_json",
    "run_qa02",
    "sha256_file",
    "ssm_script",
    "synthetic_capabilities",
    "synthetic_identity",
    "write_identity",
]
