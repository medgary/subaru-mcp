"""Explicit, read-only mapping of selected RomRaider definitions."""

import re
from collections.abc import Iterable

from subaru_mcp.registry.model import (
    ParameterDefinition,
    ParameterRegistry,
    Priority,
    Protocol,
    module_of,
)
from subaru_mcp.registry.romraider import (
    RomRaiderAddress,
    RomRaiderConversion,
    RomRaiderParameter,
)


class RomRaiderMappingError(ValueError):
    """Invalid or unsupported mapping."""


_ENGINE_TARGETS = (None, "1", "3")


def _is_digit(value: object) -> bool:
    return isinstance(value, str) and value.isdigit()


_CATALOG = {
    "P70": (0xD9, "misfire count", "x", "identity", Priority.CRITICAL, 10),
    "P63": (0xCE, "misfire count", "x", "identity", Priority.HIGH, 5),
    "P64": (0xCF, "misfire count", "x", "identity", Priority.HIGH, 5),
    "P69": (0xD8, "misfire count", "x", "identity", Priority.HIGH, 5),
    "P1": (7, "%", "x*100/255", "percent_u8", Priority.HIGH, 5),
    "P2": (8, "C", "x-40", "temperature_offset_40", Priority.LOW, 1),
    "P3": (9, "%", "(x-128)*100/128", "signed_percent_u8", Priority.NORMAL, 2),
    "P4": (10, "%", "(x-128)*100/128", "signed_percent_u8", Priority.NORMAL, 2),
}


def convert_u8(conversion: str, raw: int) -> float:
    """Apply an approved unsigned-byte conversion."""
    if not isinstance(conversion, str):
        raise RomRaiderMappingError("Invalid conversion ID")
    if type(raw) is not int or not 0 <= raw <= 255:
        raise RomRaiderMappingError("Expected an unsigned byte")
    if conversion == "identity":
        return float(raw)
    if conversion == "percent_u8":
        return raw * 100 / 255
    if conversion == "temperature_offset_40":
        return float(raw - 40)
    if conversion == "signed_percent_u8":
        return (raw - 128) * 100 / 128
    raise RomRaiderMappingError("Unsupported conversion")


def convert_u16(conversion: str, raw: int) -> float:
    """Apply an approved sixteen-bit conversion, the value taken big-endian."""
    if not isinstance(conversion, str):
        raise RomRaiderMappingError("Invalid conversion ID")
    if type(raw) is not int or not 0 <= raw <= 0xFFFF:
        raise RomRaiderMappingError("Expected an unsigned sixteen-bit value")
    if conversion == "rpm_quarter":
        return raw / 4
    if conversion == "maf_gs":
        return raw / 100
    raise RomRaiderMappingError("Unsupported conversion")


def _map_one(parameter: RomRaiderParameter, unit: str) -> ParameterDefinition:
    address, expected_unit, expression, conversion, priority, hz = _CATALOG[
        parameter.id
    ]
    if unit != expected_unit:
        raise RomRaiderMappingError("Unsupported unit")
    # `target` is the module, not the units: "1" engine ECU, "2" transmission (TCU),
    # "3" both. The engine ECU answers for 1 and 3 alike; "2" is the TCU's own, and
    # records written by hand before the field existed carry None.
    if parameter.target not in _ENGINE_TARGETS:
        module = (
            module_of(int(parameter.target)) if _is_digit(parameter.target) else None
        )
        raise RomRaiderMappingError(
            "Parameter belongs to another module"
            + (" (" + module + ")" if module else "")
        )
    if not isinstance(parameter.addresses, tuple) or len(parameter.addresses) != 1:
        raise RomRaiderMappingError("Expected one address")
    item = parameter.addresses[0]
    if not isinstance(item, RomRaiderAddress):
        raise RomRaiderMappingError("Invalid address record")
    if (
        type(item.address) is not int
        or item.address != address
        or type(item.length) is not int
        or item.length != 1
        or item.bit is not None
    ):
        raise RomRaiderMappingError("Unsupported address metadata")
    if not isinstance(parameter.conversions, tuple) or any(
        not isinstance(item, RomRaiderConversion) for item in parameter.conversions
    ):
        raise RomRaiderMappingError("Invalid conversion records")
    matches = [item for item in parameter.conversions if item.units == unit]
    if len(matches) != 1:
        raise RomRaiderMappingError("Missing or ambiguous conversion")
    selected = matches[0]
    if (
        selected.expression != expression
        or selected.storage_type not in (None, "uint8")
        or selected.endian not in (None, "big", "little")
        or selected.has_replacements is not False
    ):
        raise RomRaiderMappingError("Unsupported conversion metadata")
    if (
        not isinstance(parameter.source, str)
        or not parameter.source.strip()
        or not isinstance(parameter.sha256, str)
        or re.fullmatch(r"[0-9a-f]{64}", parameter.sha256) is None
    ):
        raise RomRaiderMappingError("Invalid provenance")
    try:
        return ParameterDefinition(
            id=parameter.id.lower(),
            name=parameter.name,
            description=parameter.description,
            protocol=Protocol.SSM,
            address=address,
            byte_length=1,
            unit=unit,
            conversion=conversion,
            capability=parameter.capability,
            priority=priority,
            target_hz=hz,
            source=f"{parameter.source} sha256={parameter.sha256} id={parameter.id}",
        )
    except ValueError as exc:
        raise RomRaiderMappingError("Invalid parameter metadata") from exc


def map_romraider(
    parameters: Iterable[RomRaiderParameter],
    *,
    selections: Iterable[tuple[str, str]],
) -> ParameterRegistry:
    """Map explicit (original ID, unit) selections in selection order."""
    indexed: dict[str, RomRaiderParameter] = {}
    for parameter in parameters:
        if not isinstance(parameter, RomRaiderParameter):
            raise RomRaiderMappingError("Invalid parameter record")
        if not isinstance(parameter.id, str) or not parameter.id:
            raise RomRaiderMappingError("Invalid source ID")
        if parameter.id in indexed:
            raise RomRaiderMappingError("Duplicate source ID")
        indexed[parameter.id] = parameter
    definitions: list[ParameterDefinition] = []
    seen: set[str] = set()
    for selection in selections:
        if not isinstance(selection, tuple) or len(selection) != 2:
            raise RomRaiderMappingError("Invalid selection record")
        pid, unit = selection
        if not isinstance(pid, str) or not isinstance(unit, str):
            raise RomRaiderMappingError("Invalid selection fields")
        if pid not in _CATALOG or pid not in indexed or pid in seen:
            raise RomRaiderMappingError("Unknown, missing or duplicate selection")
        definitions.append(_map_one(indexed[pid], unit))
        seen.add(pid)
    return ParameterRegistry(definitions)
