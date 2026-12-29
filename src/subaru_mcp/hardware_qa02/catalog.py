"""Closed catalog of the eight approved Hardware QA-02 SSM definitions."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType

from subaru_mcp.registry.mapping import convert_u8
from subaru_mcp.registry.model import (
    Capability,
    ParameterDefinition,
    ParameterRegistry,
    Priority,
    Protocol,
)


class CatalogError(ValueError):
    """Unknown, duplicate or substituted catalog metadata."""


_REFERENCE = (
    "subaru-ssm-dashboard 94c2df3ca4b92e55a30b9350eed05eda368265d0 "
    "tools/romraider/logger_METRIC_EN_v370.xml.gz "
    "sha256=e5fa42e381eae904437f87319bd891cc497340d1c4758dde6f652f8eeeccc68f"
)


@dataclass(frozen=True)
class _Approved:
    identifier: str
    name: str
    address: int
    capability: Capability
    unit: str
    conversion: str
    priority: Priority
    target_hz: float
    original_id: str


_APPROVED = (
    _Approved(
        "p70",
        "Roughness Cylinder #4",
        0xD9,
        Capability(55, 4),
        "misfire count",
        "identity",
        Priority.CRITICAL,
        10.0,
        "P70",
    ),
    _Approved(
        "p63",
        "Roughness Cylinder #1",
        0xCE,
        Capability(55, 7),
        "misfire count",
        "identity",
        Priority.HIGH,
        5.0,
        "P63",
    ),
    _Approved(
        "p64",
        "Roughness Cylinder #2",
        0xCF,
        Capability(55, 6),
        "misfire count",
        "identity",
        Priority.HIGH,
        5.0,
        "P64",
    ),
    _Approved(
        "p69",
        "Roughness Cylinder #3",
        0xD8,
        Capability(55, 5),
        "misfire count",
        "identity",
        Priority.HIGH,
        5.0,
        "P69",
    ),
    _Approved(
        "p1",
        "Relative Engine Load",
        0x000007,
        Capability(8, 7),
        "%",
        "percent_u8",
        Priority.HIGH,
        5.0,
        "P1",
    ),
    _Approved(
        "p2",
        "Coolant Temperature",
        0x000008,
        Capability(8, 6),
        "C",
        "temperature_offset_40",
        Priority.LOW,
        1.0,
        "P2",
    ),
    _Approved(
        "p3",
        "A/F Correction #1",
        0x000009,
        Capability(8, 5),
        "%",
        "signed_percent_u8",
        Priority.NORMAL,
        2.0,
        "P3",
    ),
    _Approved(
        "p4",
        "A/F Learning #1",
        0x00000A,
        Capability(8, 4),
        "%",
        "signed_percent_u8",
        Priority.NORMAL,
        2.0,
        "P4",
    ),
)


def _definition(item: _Approved) -> ParameterDefinition:
    return ParameterDefinition(
        id=item.identifier,
        name=item.name,
        description=item.name,
        protocol=Protocol.SSM,
        address=item.address,
        byte_length=1,
        unit=item.unit,
        conversion=item.conversion,
        capability=item.capability,
        priority=item.priority,
        target_hz=item.target_hz,
        source=f"{_REFERENCE} id={item.original_id}",
    )


TRUSTED_DEFINITIONS: tuple[ParameterDefinition, ...] = tuple(
    _definition(item) for item in _APPROVED
)
TRUSTED_BY_ID: Mapping[str, ParameterDefinition] = MappingProxyType(
    {item.id: item for item in TRUSTED_DEFINITIONS}
)


def validate_definition_set(
    definitions: Iterable[ParameterDefinition],
) -> tuple[ParameterDefinition, ...]:
    """Reject unknown, substituted, duplicate-ID or duplicate-address entries."""
    items = tuple(definitions)
    seen_ids: set[str] = set()
    seen_addresses: set[int] = set()
    for item in items:
        if not isinstance(item, ParameterDefinition):
            raise CatalogError("Invalid definition")
        trusted = TRUSTED_BY_ID.get(item.id)
        if trusted is None or item != trusted:
            raise CatalogError("Unknown or substituted definition")
        if item.id in seen_ids or item.address in seen_addresses:
            raise CatalogError("Duplicate catalog entry")
        seen_ids.add(item.id)
        seen_addresses.add(item.address)
    return items


def registry_for_ids(ids: Sequence[str]) -> ParameterRegistry:
    """Build a registry containing only the selected entries in profile order."""
    selected: list[ParameterDefinition] = []
    seen: set[str] = set()
    for identifier in ids:
        if not isinstance(identifier, str) or identifier in seen:
            raise CatalogError("Duplicate or invalid catalog ID")
        item = TRUSTED_BY_ID.get(identifier)
        if item is None:
            raise CatalogError("Unknown catalog ID")
        selected.append(item)
        seen.add(identifier)
    return ParameterRegistry(validate_definition_set(selected))


def convert_value(definition: ParameterDefinition, raw: int) -> float:
    """Use the shared conversion catalog, never an XML or CLI supplied formula."""
    validate_definition_set((definition,))
    return convert_u8(definition.conversion, raw)
