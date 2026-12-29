"""Q2-05: the closed Hardware QA-02 catalog and profiles."""

from __future__ import annotations

import dataclasses
from typing import Any

import pytest
from hardware_qa02_support import capabilities, make_identity

from subaru_mcp.hardware_qa02.catalog import (
    TRUSTED_BY_ID,
    TRUSTED_DEFINITIONS,
    CatalogError,
    convert_value,
    registry_for_ids,
    validate_definition_set,
)
from subaru_mcp.hardware_qa02.profiles import (
    PROFILE_BY_OPERATION,
    PROFILE_BY_STAGE,
    PROFILES,
    Operation,
    sample_positions,
)
from subaru_mcp.registry.capability import CapabilityStatus
from subaru_mcp.registry.model import Priority, Protocol
from subaru_mcp.registry.ssm_resolver import resolve_ssm


def test_catalog_is_exactly_the_eight_verified_definitions() -> None:
    expected = [
        ("p70", 0xD9, 55, 4, "misfire count", "identity", Priority.CRITICAL, 10),
        ("p63", 0xCE, 55, 7, "misfire count", "identity", Priority.HIGH, 5),
        ("p64", 0xCF, 55, 6, "misfire count", "identity", Priority.HIGH, 5),
        ("p69", 0xD8, 55, 5, "misfire count", "identity", Priority.HIGH, 5),
        ("p1", 7, 8, 7, "%", "percent_u8", Priority.HIGH, 5),
        ("p2", 8, 8, 6, "C", "temperature_offset_40", Priority.LOW, 1),
        ("p3", 9, 8, 5, "%", "signed_percent_u8", Priority.NORMAL, 2),
        ("p4", 10, 8, 4, "%", "signed_percent_u8", Priority.NORMAL, 2),
    ]
    actual = [
        (
            item.id,
            item.address,
            item.capability.byte_index if item.capability is not None else None,
            item.capability.bit if item.capability is not None else None,
            item.unit,
            item.conversion,
            item.priority,
            item.target_hz,
        )
        for item in TRUSTED_DEFINITIONS
    ]
    assert actual == expected
    assert [item.id for item in TRUSTED_DEFINITIONS] == [
        "p70",
        "p63",
        "p64",
        "p69",
        "p1",
        "p2",
        "p3",
        "p4",
    ]
    assert all(item.protocol is Protocol.SSM for item in TRUSTED_DEFINITIONS)
    assert all(item.byte_length == 1 for item in TRUSTED_DEFINITIONS)
    assert len(TRUSTED_BY_ID) == 8


def test_catalog_ids_and_addresses_are_unique() -> None:
    ids = [item.id for item in TRUSTED_DEFINITIONS]
    addresses = [item.address for item in TRUSTED_DEFINITIONS]
    assert len(ids) == len(set(ids))
    assert len(addresses) == len(set(addresses))


def test_profile_table_matches_the_approved_limits() -> None:
    expected = [
        ("HW-07", Operation.ROUGHNESS_4, "off", ("p70",), 1, 0, 1),
        (
            "HW-08",
            Operation.ROUGHNESS_ALL,
            "off",
            ("p70", "p63", "p64", "p69"),
            1,
            250,
            4,
        ),
        (
            "HW-09",
            Operation.CONTEXT,
            "off",
            ("p1", "p2", "p3", "p4"),
            1,
            250,
            4,
        ),
        (
            "HW-10",
            Operation.TIMING,
            "off",
            ("p70", "p63", "p64", "p69"),
            5,
            250,
            20,
        ),
        (
            "HW-11",
            Operation.IDLE,
            "idle",
            ("p70", "p63", "p64", "p69", "p1", "p2", "p3", "p4"),
            3,
            500,
            24,
        ),
    ]
    actual = [
        (
            profile.stage,
            profile.operation,
            profile.engine_state,
            profile.ids,
            profile.cycles,
            profile.interval_ms,
            profile.planned_count,
        )
        for profile in PROFILES
    ]
    assert actual == expected
    assert set(PROFILE_BY_OPERATION) == {item.operation for item in PROFILES}
    assert set(PROFILE_BY_STAGE) == {item.stage for item in PROFILES}


def test_sample_positions_are_deterministic_and_cycle_ordered() -> None:
    positions = sample_positions(PROFILE_BY_STAGE["HW-11"])
    assert len(positions) == 24
    assert positions[:8] == tuple(
        (index, 1, identifier)
        for index, identifier in enumerate(
            ("p70", "p63", "p64", "p69", "p1", "p2", "p3", "p4"),
            start=1,
        )
    )
    assert positions[8] == (9, 2, "p70")
    assert positions[-1] == (24, 3, "p4")


def test_registry_for_ids_selects_unique_trusted_definitions() -> None:
    registry = registry_for_ids(("p63", "p70", "p1"))
    assert [item.id for item in registry.definitions()] == ["p63", "p70", "p1"]
    assert [item.address for item in registry.definitions()] == [0xCE, 0xD9, 7]


@pytest.mark.parametrize(
    "ids",
    [
        ("p70", "p70"),
        ("p70", "unknown"),
        ("",),
        ("P70",),
        ("p70", "p70", "p1"),
    ],
)
def test_registry_for_ids_rejects_duplicates_and_unknown_ids(
    ids: tuple[str, ...],
) -> None:
    with pytest.raises(CatalogError):
        registry_for_ids(ids)


def test_definition_set_rejects_substitution_and_duplicate_address() -> None:
    p70 = TRUSTED_BY_ID["p70"]
    p63 = TRUSTED_BY_ID["p63"]
    assert validate_definition_set((p70, p63)) == (p70, p63)
    with pytest.raises(CatalogError):
        validate_definition_set((dataclasses.replace(p70, address=0x123),))
    with pytest.raises(CatalogError):
        validate_definition_set((dataclasses.replace(p70, conversion="percent_u8"),))
    with pytest.raises(CatalogError):
        validate_definition_set((p70, dataclasses.replace(p63, address=p70.address)))
    with pytest.raises(CatalogError):
        validate_definition_set((p70, p70))


@pytest.mark.parametrize(
    ("conversion", "expected"),
    [
        ("identity", {0: 0.0, 1: 1.0, 127: 127.0, 128: 128.0, 254: 254.0, 255: 255.0}),
        (
            "percent_u8",
            {
                0: 0.0,
                1: 100 / 255,
                127: 12700 / 255,
                128: 12800 / 255,
                254: 25400 / 255,
                255: 100.0,
            },
        ),
        (
            "temperature_offset_40",
            {0: -40.0, 1: -39.0, 127: 87.0, 128: 88.0, 254: 214.0, 255: 215.0},
        ),
        (
            "signed_percent_u8",
            {
                0: -100.0,
                1: -99.21875,
                127: -0.78125,
                128: 0.0,
                254: 98.4375,
                255: 99.21875,
            },
        ),
    ],
)
def test_conversion_boundaries_preserve_zero(
    conversion: str, expected: dict[int, float]
) -> None:
    item = next(
        definition
        for definition in TRUSTED_DEFINITIONS
        if definition.conversion == conversion
    )
    for raw, value in expected.items():
        assert convert_value(item, raw) == value
    with pytest.raises(ValueError):
        convert_value(item, -1)
    with pytest.raises(ValueError):
        convert_value(item, 256)
    with pytest.raises(ValueError):
        convert_value(item, True)


def test_all_four_roughness_and_context_bits_are_supported() -> None:
    identity = make_identity()
    for item in TRUSTED_DEFINITIONS:
        assert resolve_ssm(item, identity).status is CapabilityStatus.SUPPORTED


def test_capability_bit_positions_match_raw_map() -> None:
    caps = capabilities()
    assert caps[47] & 0xF0 == 0xF0
    assert caps[0] & 0xF0 == 0xF0
    assert len(caps) == 96
    raw: dict[str, Any] = {"caps": caps}
    assert raw["caps"][47] == 0xF0
