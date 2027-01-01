"""Closed catalog of the eight approved Hardware QA-02 SSM definitions."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType

from subaru_mcp.registry.mapping import convert_u8, convert_u16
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
    byte_length: int = 1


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


# Two-byte definitions approved for the group path (D-19). They stay apart from the
# eight QA-02 entries: that set is closed by its own acceptance, and the catalog
# feature reads it as "exactly these eight".
_WIDE_APPROVED = (
    # RomRaider logger_METRIC_EN_v370: P8 "Engine Speed", address length="2",
    # expr x/4, capability 8:0, and P12 "Mass Airflow", address length="2",
    # expr x/100, capability 9:4. Cross-checked against pySSM2 src/logger.py and
    # the SSM dashboard EcuParams.kt, which use the same pairs and byte order —
    # see docs/research/ssm2-multibyte-cross-check.md.
    _Approved(
        "p8",
        "Engine Speed",
        0x00000E,
        Capability(8, 0),
        "rpm",
        "rpm_quarter",
        Priority.HIGH,
        # The group carries four addresses at 450 ms, so two values a second is
        # the most this path can deliver. These are scheduling hints derived from
        # our own period decision (D-21), not figures taken from the car.
        2.0,
        "P8",
        byte_length=2,
    ),
    _Approved(
        "p12",
        "Mass Airflow",
        0x000013,
        Capability(9, 4),
        "g/s",
        "maf_gs",
        Priority.NORMAL,
        2.0,
        "P12",
        byte_length=2,
    ),
)


def _definition(item: _Approved) -> ParameterDefinition:
    return ParameterDefinition(
        id=item.identifier,
        name=item.name,
        description=item.name,
        protocol=Protocol.SSM,
        address=item.address,
        byte_length=item.byte_length,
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
TRUSTED_WIDE_DEFINITIONS: tuple[ParameterDefinition, ...] = tuple(
    _definition(item) for item in _WIDE_APPROVED
)
# The group path may read the eight single-byte entries and the two wide ones.
GROUP_DEFINITIONS: tuple[ParameterDefinition, ...] = (
    TRUSTED_DEFINITIONS + TRUSTED_WIDE_DEFINITIONS
)
GROUP_BY_ID: Mapping[str, ParameterDefinition] = MappingProxyType(
    {item.id: item for item in GROUP_DEFINITIONS}
)


def _spans(items: Sequence[ParameterDefinition]) -> dict[int, str]:
    """Every address belongs to at most one entry: a wide value owns its bytes."""
    used: dict[int, str] = {}
    for item in items:
        for address in range(item.address, item.address + item.byte_length):
            if address in used:
                raise CatalogError(
                    f"Overlapping catalog entries: {item.id} and {used[address]}"
                )
            used[address] = item.id
    return used


# The approved set is a constant, so prove its invariant once at import: a bad
# edit of the table must not reach the product path. `validate_definition_set`
# keeps its own scan for a future dynamic catalogue, but that scan cannot fail
# while every accepted item is byte-equal to a trusted one -- the two checks are
# therefore equivalent mutants, and the invariant is pinned by the tests.
_spans(GROUP_DEFINITIONS)


def validate_definition_set(
    definitions: Iterable[ParameterDefinition],
) -> tuple[ParameterDefinition, ...]:
    """Reject unknown, substituted, duplicate or overlapping entries.

    A wider parameter owns every address it spans, so two entries may not share a
    byte even when their first addresses differ.
    """
    items = tuple(definitions)
    seen_ids: set[str] = set()
    for item in items:
        if not isinstance(item, ParameterDefinition):
            raise CatalogError("Invalid definition")
        trusted = GROUP_BY_ID.get(item.id)
        if trusted is None or item != trusted:
            raise CatalogError("Unknown or substituted definition")
        if item.id in seen_ids:
            raise CatalogError("Duplicate catalog entry")
        seen_ids.add(item.id)
    _spans(items)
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
    if definition.byte_length == 1:
        return convert_u8(definition.conversion, raw)
    if definition.byte_length == 2:
        return convert_u16(definition.conversion, raw)
    raise CatalogError("Unsupported value width")
