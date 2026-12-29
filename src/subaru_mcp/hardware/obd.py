"""Read-only OBD-II inventory and snapshot branch."""

from __future__ import annotations

import asyncio
import math
import re
from time import perf_counter
from typing import Any

from subaru_mcp.elm.driver import ElmDriver, ElmResponseError
from subaru_mcp.elm.protocol import parse_protocol_code, parse_protocol_name
from subaru_mcp.exceptions import TransportError
from subaru_mcp.hardware.config import HardwareConfig, Operation
from subaru_mcp.hardware.report import (
    elapsed_ms,
    fail,
    record_step,
    safe_error_code,
    utc_now,
)
from subaru_mcp.obd.client import ObdClient
from subaru_mcp.obd.evidence import ObdCapabilityEvidence
from subaru_mcp.obd.pids import PID_LENGTHS, supported_pids
from subaru_mcp.registry.capability import CapabilityStatus
from subaru_mcp.registry.model import ParameterDefinition, Priority, Protocol
from subaru_mcp.registry.obd_resolver import resolve_obd
from subaru_mcp.transport.base import Transport

_SOURCE = "Hardware QA-01 D3"
_BITMAP_RESPONSE = re.compile(r"4100[0-9A-Fa-f]{8}")


class DiscoveryObservation:
    """In-memory command progress for safe interrupted-discovery reporting."""

    def __init__(self) -> None:
        self.attempted: list[str] = []
        self.completed: dict[str, tuple[str, ...]] = {}

    @property
    def last_attempted(self) -> str | None:
        return self.attempted[-1] if self.attempted else None


class ObservedElmDriver(ElmDriver):
    """Use the existing driver and record OBD command progress without changing it."""

    def __init__(
        self,
        transport: Transport,
        *,
        timeout: float,
        observation: DiscoveryObservation,
    ) -> None:
        super().__init__(transport, timeout=timeout)
        self.observation = observation

    async def obd_command(self, command: str) -> tuple[str, ...]:
        self.observation.attempted.append(command)
        replies = await super().obd_command(command)
        self.observation.completed[command] = replies
        return replies


def _definition(
    identifier: str,
    name: str,
    address: int,
    unit: str,
) -> ParameterDefinition:
    return ParameterDefinition(
        id=identifier,
        name=name,
        description=name,
        protocol=Protocol.OBD,
        address=address,
        byte_length=PID_LENGTHS[address],
        unit=unit,
        conversion="obd_pid",
        capability=None,
        priority=Priority.NORMAL,
        target_hz=1.0,
        source=_SOURCE,
    )


OBD_PARAMETERS: tuple[ParameterDefinition, ...] = (
    _definition("calculated_load", "Calculated load", 0x04, "%"),
    _definition("coolant_temperature", "Engine coolant temperature", 0x05, "°C"),
    _definition(
        "short_term_fuel_trim_bank_1",
        "Short-term fuel trim, bank 1",
        0x06,
        "%",
    ),
    _definition(
        "long_term_fuel_trim_bank_1",
        "Long-term fuel trim, bank 1",
        0x07,
        "%",
    ),
    _definition(
        "intake_manifold_pressure",
        "Absolute intake manifold pressure",
        0x0B,
        "kPa",
    ),
    _definition("engine_speed", "Engine speed", 0x0C, "rpm"),
    _definition("vehicle_speed", "Vehicle speed", 0x0D, "km/h"),
    _definition("timing_advance", "Ignition timing advance", 0x0E, "deg"),
    _definition("intake_air_temperature", "Intake air temperature", 0x0F, "°C"),
    _definition("mass_air_flow", "Mass air flow", 0x10, "g/s"),
    _definition("throttle_position", "Throttle position", 0x11, "%"),
    _definition("barometric_pressure", "Barometric pressure", 0x33, "kPa"),
)

_DEFINITIONS_BY_ADDRESS = {
    definition.address: definition for definition in OBD_PARAMETERS
}
_ALLOWED_SNAPSHOT_PIDS = frozenset(_DEFINITIONS_BY_ADDRESS)


def new_obd_section(operation: Operation) -> dict[str, Any]:
    read_status = (
        "not_requested" if operation is Operation.INVENTORY else "not_attempted"
    )
    return {
        "pages": [
            {
                "request_pid": "00",
                "range": "01-20",
                "status": "not_requested",
                "bitmap": None,
            },
            {
                "request_pid": "20",
                "range": "21-40",
                "status": "not_requested",
                "bitmap": None,
            },
        ],
        "advertised_pids": [],
        "unregistered_advertised_pids": [],
        "continuation": {
            "first_to_second": None,
            "second_to_third": None,
            "third_page_requested": False,
        },
        "candidates": [
            {
                "pid": f"{definition.address:02X}",
                "unit": definition.unit,
                "support": "unknown",
                "reason_code": "not_discovered",
                "read_status": read_status,
                "value": None,
                "measured_utc": None,
                "elapsed_ms": None,
            }
            for definition in OBD_PARAMETERS
        ],
    }


def _page_values(bitmap: bytes, base: int) -> frozenset[int]:
    # Reuse the existing decoder. The low bit is the next-page indicator,
    # not a scalar PID; removing it also keeps the second page in 21..40.
    return frozenset(pid + base for pid in supported_pids(bitmap) if pid != 0x20)


def _apply_evidence(
    report: dict[str, Any],
    evidence: ObdCapabilityEvidence,
) -> None:
    section = report["obd"]
    pages = section["pages"]
    first = evidence.first
    second = evidence.second
    advertised: set[int] = set()
    if first is None:
        pages[0]["status"] = "no_data"
        pages[0]["bitmap"] = None
        pages[1]["status"] = "skipped"
        pages[1]["bitmap"] = None
        section["continuation"] = {
            "first_to_second": None,
            "second_to_third": None,
            "third_page_requested": False,
        }
    else:
        pages[0]["status"] = "ok"
        pages[0]["bitmap"] = first.hex().upper()
        advertised.update(_page_values(first, 0))
        first_continues = bool(first[3] & 1)
        if not first_continues:
            pages[1]["status"] = "not_requested"
            pages[1]["bitmap"] = None
        elif second is None:
            pages[1]["status"] = "no_data"
            pages[1]["bitmap"] = None
        else:
            pages[1]["status"] = "ok"
            pages[1]["bitmap"] = second.hex().upper()
            advertised.update(_page_values(second, 0x20))
        section["continuation"] = {
            "first_to_second": first_continues,
            "second_to_third": (bool(second[3] & 1) if second is not None else None),
            "third_page_requested": False,
        }
    ordered = sorted(advertised)
    section["advertised_pids"] = [f"{pid:02X}" for pid in ordered]
    section["unregistered_advertised_pids"] = [
        f"{pid:02X}" for pid in ordered if pid not in _DEFINITIONS_BY_ADDRESS
    ]
    for candidate, definition in zip(
        section["candidates"], OBD_PARAMETERS, strict=True
    ):
        resolved = resolve_obd(definition, evidence)
        candidate["support"] = resolved.status.value
        candidate["reason_code"] = resolved.reason_code.value


def _mark_unsupported_snapshot(report: dict[str, Any]) -> None:
    if report["operation"] != Operation.SNAPSHOT.value:
        return
    for candidate in report["obd"]["candidates"]:
        if candidate["support"] == "unsupported":
            candidate["read_status"] = "skipped"


def _mark_discovery_unknown(report: dict[str, Any]) -> None:
    section = report["obd"]
    for page in section["pages"]:
        page["status"] = "unknown"
        page["bitmap"] = None
    section["advertised_pids"] = []
    section["unregistered_advertised_pids"] = []
    section["continuation"] = {
        "first_to_second": None,
        "second_to_third": None,
        "third_page_requested": False,
    }


def _bitmap_from_replies(replies: tuple[str, ...] | None) -> bytes | None:
    if replies is None or len(replies) != 1:
        return None
    compact = replies[0].replace(" ", "").replace("\t", "")
    if _BITMAP_RESPONSE.fullmatch(compact) is None:
        return None
    return bytes.fromhex(compact)[2:]


def _apply_interrupted_discovery(
    report: dict[str, Any], observation: DiscoveryObservation
) -> None:
    if not observation.attempted:
        return
    first = (
        _bitmap_from_replies(observation.completed.get("0100"))
        if "0100" in observation.attempted
        else None
    )
    if first is None:
        _mark_discovery_unknown(report)
        if "0120" not in observation.attempted:
            report["obd"]["pages"][1]["status"] = "skipped"
        return

    _apply_evidence(report, ObdCapabilityEvidence(first=first))
    pages = report["obd"]["pages"]
    if "0120" in observation.attempted:
        pages[1]["status"] = "unknown"
    elif first[3] & 1:
        pages[1]["status"] = "skipped"
    pages[1]["bitmap"] = None
    _mark_unsupported_snapshot(report)


def _discovery_command(observation: DiscoveryObservation) -> str | None:
    command = observation.last_attempted
    if command in {"0100", "0120"}:
        return command
    return None


def _confirmed_protocol(value: dict[str, str | bool]) -> dict[str, Any]:
    return {
        "code": value["code"],
        "automatic": value["automatic"],
        "family": value["family"],
    }


def _matches_probe_protocol(
    config: HardwareConfig, actual: dict[str, str | bool]
) -> bool:
    expected = config.probe.protocol
    return (
        actual["name"] == expected.name
        and actual["code"] == expected.code
        and actual["automatic"] == expected.automatic
        and actual["family"] == expected.family
    )


def _assert_snapshot_allowed(
    definition: ParameterDefinition, evidence: ObdCapabilityEvidence
) -> bool:
    if definition.address not in _ALLOWED_SNAPSHOT_PIDS:
        return False
    resolved = resolve_obd(definition, evidence)
    return resolved.status is CapabilityStatus.SUPPORTED


async def run_obd(
    config: HardwareConfig,
    driver: ElmDriver,
    report: dict[str, Any],
    observation: DiscoveryObservation | None = None,
) -> None:
    if observation is None:
        observation = DiscoveryObservation()
    client = ObdClient(driver)
    section = report["obd"]

    report["last_phase"] = "obd_select_protocol"
    started = perf_counter()
    try:
        selected = await driver.protocol_command("ATSP0")
    except asyncio.CancelledError:
        record_step(
            report,
            "obd_select_protocol",
            command="ATSP0",
            started=started,
            error_code="operation_timeout",
        )
        fail(
            report,
            status="error",
            phase="obd_select_protocol",
            error_code="operation_timeout",
        )
        raise
    except Exception as error:  # noqa: BLE001 - map every operation failure safely
        code = safe_error_code(error)
        record_step(
            report,
            "obd_select_protocol",
            command="ATSP0",
            started=started,
            error_code=code,
        )
        fail(
            report,
            status="error",
            phase="obd_select_protocol",
            error_code=code,
        )
        return
    if selected != ("OK",):
        record_step(
            report,
            "obd_select_protocol",
            command="ATSP0",
            started=started,
            error_code="adapter_not_ok",
        )
        fail(
            report,
            status="error",
            phase="obd_select_protocol",
            error_code="adapter_not_ok",
        )
        return
    record_step(
        report,
        "obd_select_protocol",
        command="ATSP0",
        started=started,
    )

    report["last_phase"] = "obd_discovery"
    started = perf_counter()
    try:
        evidence = await client.discover_evidence()
    except asyncio.CancelledError:
        _apply_interrupted_discovery(report, observation)
        record_step(
            report,
            "obd_discovery",
            command=_discovery_command(observation),
            started=started,
            error_code="operation_timeout",
        )
        fail(
            report,
            status=(
                "partial" if report["obd"]["pages"][0]["status"] == "ok" else "error"
            ),
            phase="obd_discovery",
            error_code="operation_timeout",
        )
        raise
    except Exception as error:  # noqa: BLE001 - map every operation failure safely
        code = safe_error_code(error)
        if isinstance(error, (TimeoutError, TransportError)):
            _apply_interrupted_discovery(report, observation)
            status = (
                "partial" if report["obd"]["pages"][0]["status"] == "ok" else "error"
            )
        else:
            _mark_discovery_unknown(report)
            status = "error"
        record_step(
            report,
            "obd_discovery",
            command=_discovery_command(observation),
            started=started,
            error_code=code,
        )
        fail(
            report,
            status=status,
            phase="obd_discovery",
            error_code=code,
        )
        return
    record_step(
        report,
        "obd_discovery",
        command=None,
        started=started,
    )
    _apply_evidence(report, evidence)
    _mark_unsupported_snapshot(report)

    if evidence.first is None:
        fail(
            report,
            status="partial",
            phase="obd_discovery",
            error_code="first_bitmap_unavailable",
        )
        return
    if evidence.first[3] & 1 and evidence.second is None:
        fail(
            report,
            status="partial",
            phase="obd_discovery",
            error_code="second_bitmap_unavailable",
        )
        return

    report["last_phase"] = "protocol_check"
    started = perf_counter()
    try:
        name = parse_protocol_name(await driver.protocol_command("ATDP"))
    except asyncio.CancelledError:
        record_step(
            report,
            "protocol_check",
            command="ATDP",
            started=started,
            error_code="operation_timeout",
        )
        fail(
            report,
            status="partial",
            phase="protocol_check",
            error_code="operation_timeout",
        )
        raise
    except Exception as error:  # noqa: BLE001 - map every operation failure safely
        code = safe_error_code(error)
        record_step(
            report,
            "protocol_check",
            command="ATDP",
            started=started,
            error_code=code,
        )
        fail(
            report,
            status="error",
            phase="protocol_check",
            error_code=code,
        )
        return
    record_step(
        report,
        "protocol_check",
        command="ATDP",
        started=started,
    )

    started = perf_counter()
    try:
        actual = parse_protocol_code(
            name,
            await driver.protocol_command("ATDPN"),
        )
    except asyncio.CancelledError:
        record_step(
            report,
            "protocol_check",
            command="ATDPN",
            started=started,
            error_code="operation_timeout",
        )
        fail(
            report,
            status="partial",
            phase="protocol_check",
            error_code="operation_timeout",
        )
        raise
    except Exception as error:  # noqa: BLE001 - map every operation failure safely
        code = safe_error_code(error)
        record_step(
            report,
            "protocol_check",
            command="ATDPN",
            started=started,
            error_code=code,
        )
        fail(
            report,
            status="error",
            phase="protocol_check",
            error_code=code,
        )
        return
    record_step(
        report,
        "protocol_check",
        command="ATDPN",
        started=started,
    )
    report["protocol"]["confirmed"] = _confirmed_protocol(actual)
    if not _matches_probe_protocol(config, actual):
        fail(
            report,
            status="error",
            phase="protocol_check",
            error_code="protocol_mismatch",
        )
        return

    if config.operation is Operation.INVENTORY:
        report["status"] = "ok"
        report["error_code"] = None
        report["last_phase"] = "complete"
        return

    supported = [
        (candidate, definition)
        for candidate, definition in zip(
            section["candidates"], OBD_PARAMETERS, strict=True
        )
        if candidate["support"] == "supported"
    ]
    if not supported:
        fail(
            report,
            status="error",
            phase="obd_plan",
            error_code="empty_snapshot",
        )
        return

    for position, (candidate, definition) in enumerate(supported, start=1):
        if not _assert_snapshot_allowed(definition, evidence):
            candidate["read_status"] = "error"
            fail(
                report,
                status="partial" if position > 1 else "error",
                phase="obd_plan",
                error_code="obd_plan_inconsistent",
            )
            return
        command = f"01{definition.address:02X}"
        report["last_phase"] = "obd_read"
        started = perf_counter()
        try:
            reading = await client.read(definition.address)
        except asyncio.CancelledError:
            measured = elapsed_ms(started)
            candidate.update(
                {
                    "read_status": "error",
                    "value": None,
                    "measured_utc": utc_now(),
                    "elapsed_ms": measured,
                }
            )
            record_step(
                report,
                "obd_read",
                command=command,
                started=started,
                error_code="operation_timeout",
            )
            fail(
                report,
                status="partial" if position > 1 else "error",
                phase="obd_read",
                error_code="operation_timeout",
            )
            raise
        except ElmResponseError as error:
            if str(error) != "NO DATA":
                code = safe_error_code(error)
                measured = elapsed_ms(started)
                candidate.update(
                    {
                        "read_status": "error",
                        "value": None,
                        "measured_utc": utc_now(),
                        "elapsed_ms": measured,
                    }
                )
                record_step(
                    report,
                    "obd_read",
                    command=command,
                    started=started,
                    error_code=code,
                )
                fail(
                    report,
                    status="partial" if position > 1 else "error",
                    phase="obd_read",
                    error_code=code,
                )
                return
            measured = elapsed_ms(started)
            candidate.update(
                {
                    "read_status": "no_data",
                    "value": None,
                    "measured_utc": utc_now(),
                    "elapsed_ms": measured,
                }
            )
            record_step(
                report,
                "obd_read",
                command=command,
                started=started,
                error_code="obd_pid_no_data",
            )
            fail(
                report,
                status="partial" if position > 1 else "error",
                phase="obd_read",
                error_code="obd_pid_no_data",
            )
            return
        except Exception as error:  # noqa: BLE001 - map every read failure safely
            code = safe_error_code(error)
            measured = elapsed_ms(started)
            candidate.update(
                {
                    "read_status": "error",
                    "value": None,
                    "measured_utc": utc_now(),
                    "elapsed_ms": measured,
                }
            )
            record_step(
                report,
                "obd_read",
                command=command,
                started=started,
                error_code=code,
            )
            fail(
                report,
                status="partial" if position > 1 else "error",
                phase="obd_read",
                error_code=code,
            )
            return
        measured = elapsed_ms(started)
        value = reading.value
        if (
            not isinstance(value, (int, float))
            or isinstance(value, bool)
            or not math.isfinite(value)
        ):
            candidate.update(
                {
                    "read_status": "error",
                    "value": None,
                    "measured_utc": utc_now(),
                    "elapsed_ms": measured,
                }
            )
            record_step(
                report,
                "obd_read",
                command=command,
                started=started,
                error_code="invalid_decoded_value",
            )
            fail(
                report,
                status="partial" if position > 1 else "error",
                phase="obd_read",
                error_code="invalid_decoded_value",
            )
            return
        candidate.update(
            {
                "read_status": "ok",
                "value": float(value),
                "measured_utc": utc_now(),
                "elapsed_ms": measured,
            }
        )
        record_step(
            report,
            "obd_read",
            command=command,
            started=started,
        )
    report["status"] = "ok"
    report["error_code"] = None
    report["last_phase"] = "complete"
