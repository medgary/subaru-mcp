"""Parameter metadata and registry contracts."""

import math
import re
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType

from subaru_mcp.obd.pids import PID_LENGTHS


class Protocol(StrEnum):
    OBD = "obd"
    SSM = "ssm"


# RomRaider's `target` names the module that owns a parameter: 1 is the engine ECU,
# 2 is the transmission controller (TCU), 3 means both modules report it (the file has
# 175 / 52 / 8 of them). This product speaks only to the engine ECU, whose tester
# address is 0x7E0 and responder 0x7E8, so a parameter is readable when the engine
# module has it. A TCU parameter is refused when the catalogue is built, never on the
# wire: there is nothing to read it from, and a request would end as a timeout.
MODULE_TARGETS = {1: "ecu", 2: "tcu", 3: "both"}
ENGINE_TARGETS = frozenset({1, 3})


def module_of(target: int) -> str:
    """Name the module a RomRaider `target` value stands for."""
    try:
        return MODULE_TARGETS[target]
    except (KeyError, TypeError):
        raise ValueError("Unknown module target") from None


class Priority(StrEnum):
    CRITICAL = "critical"
    HIGH = "high"
    NORMAL = "normal"
    LOW = "low"


@dataclass(frozen=True)
class Capability:
    byte_index: int
    bit: int


@dataclass(frozen=True)
class ParameterDefinition:
    id: str
    name: str
    description: str
    protocol: Protocol
    address: int
    byte_length: int
    unit: str
    conversion: str
    capability: Capability | None
    priority: Priority
    target_hz: float
    source: str

    def __post_init__(self) -> None:
        if (
            not isinstance(self.id, str)
            or re.fullmatch(r"[a-z][a-z0-9_]*", self.id) is None
        ):
            raise ValueError("Invalid parameter ID")
        if any(
            not isinstance(value, str) or not value.strip()
            for value in (self.name, self.unit, self.source)
        ) or not isinstance(self.description, str):
            raise ValueError("Invalid parameter metadata")
        if not isinstance(self.protocol, Protocol) or not isinstance(
            self.priority, Priority
        ):
            raise ValueError("Invalid protocol or priority")  # noqa: TRY004
        if type(self.address) is not int or type(self.byte_length) is not int:
            raise ValueError("Address and length must be integers")
        if not _positive_finite(self.target_hz):
            raise ValueError("Invalid target frequency")
        if self.protocol is Protocol.OBD:
            self._validate_obd()
        else:
            self._validate_ssm()

    def _validate_obd(self) -> None:
        if self.address == 0 or self.address not in PID_LENGTHS:
            raise ValueError("Unsupported scalar PID")
        if self.byte_length != PID_LENGTHS[self.address]:
            raise ValueError("Invalid PID length")
        if (
            not isinstance(self.conversion, str)
            or self.conversion != "obd_pid"
            or self.capability is not None
        ):
            raise ValueError("Invalid OBD conversion or capability")

    def _validate_ssm(self) -> None:
        if not 1 <= self.byte_length <= 84 or not 0 <= self.address <= 0xFFFFFF:
            raise ValueError("Invalid SSM address or length")
        if self.address + self.byte_length - 1 > 0xFFFFFF:
            raise ValueError("SSM address range overflow")
        if not isinstance(self.conversion, str) or self.conversion not in (
            "identity",
            "percent_u8",
            "temperature_offset_40",
            "signed_percent_u8",
            "rpm_quarter",
            "maf_gs",
        ):
            raise ValueError("Invalid SSM conversion")
        widths = _SSM_CONVERSION_WIDTHS.get(self.conversion)
        if widths is not None and self.byte_length not in widths:
            raise ValueError("Conversion does not match the value width")
        capability = self.capability
        if not isinstance(capability, Capability):
            raise ValueError("SSM capability required")  # noqa: TRY004
        if (
            type(capability.byte_index) is not int
            or not 8 <= capability.byte_index <= 253
        ):
            raise ValueError("Invalid capability byte index")
        if type(capability.bit) is not int or not 0 <= capability.bit <= 7:
            raise ValueError("Invalid capability bit")


# A conversion only reads the width it was approved for. "identity" is absent on
# purpose: it passes raw blocks through and takes any width up to the SSM limit.
_SSM_CONVERSION_WIDTHS: dict[str, tuple[int, ...]] = {
    "percent_u8": (1,),
    "temperature_offset_40": (1,),
    "signed_percent_u8": (1,),
    "rpm_quarter": (2,),
    "maf_gs": (2,),
}


def _positive_finite(value: float) -> bool:
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value) and value > 0
    except OverflowError:
        return False


class ParameterRegistry:
    def __init__(self, definitions: Iterable[ParameterDefinition] = ()) -> None:
        items: dict[str, ParameterDefinition] = {}
        for definition in definitions:
            if not isinstance(definition, ParameterDefinition):
                raise ValueError("Invalid registry entry")  # noqa: TRY004
            if definition.id in items:
                raise ValueError(f"Duplicate parameter ID: {definition.id}")
            items[definition.id] = definition
        self._items = MappingProxyType(items)

    def get(self, parameter_id: str) -> ParameterDefinition:
        return self._items[parameter_id]

    def definitions(self) -> tuple[ParameterDefinition, ...]:
        return tuple(self._items.values())

    def for_protocol(self, protocol: Protocol) -> tuple[ParameterDefinition, ...]:
        if not isinstance(protocol, Protocol):
            raise ValueError("Invalid protocol")  # noqa: TRY004
        return tuple(item for item in self._items.values() if item.protocol is protocol)
