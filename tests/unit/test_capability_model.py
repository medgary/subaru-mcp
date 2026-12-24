"""Acceptance tests for capability resolution metadata."""

from dataclasses import FrozenInstanceError, replace
from typing import Any

import pytest

from subaru_mcp.registry.capability import CapabilityStatus, ResolvedParameter
from subaru_mcp.registry.model import (
    Capability,
    ParameterDefinition,
    Priority,
    Protocol,
)


def definition() -> ParameterDefinition:
    return ParameterDefinition(
        "p70",
        "Cylinder 4 roughness",
        "",
        Protocol.SSM,
        0xD9,
        1,
        "misfire count",
        "identity",
        Capability(55, 4),
        Priority.CRITICAL,
        10.0,
        "synthetic",
    )


def test_status_values() -> None:
    assert tuple(CapabilityStatus) == (
        CapabilityStatus.SUPPORTED,
        CapabilityStatus.UNSUPPORTED,
        CapabilityStatus.UNKNOWN,
    )
    assert tuple(item.value for item in CapabilityStatus) == (
        "supported",
        "unsupported",
        "unknown",
    )


@pytest.mark.parametrize("status", list(CapabilityStatus))
def test_valid_resolution(status: CapabilityStatus) -> None:
    original = definition()
    result = ResolvedParameter(original, status, "ECU evidence")
    assert result.definition is original
    assert result.status is status
    assert result.reason == "ECU evidence"


@pytest.mark.parametrize("invalid", [None, "p70", {}, 1, True])
def test_invalid_definition(invalid: Any) -> None:
    with pytest.raises(ValueError):
        ResolvedParameter(invalid, CapabilityStatus.UNKNOWN, "No evidence")


@pytest.mark.parametrize("invalid", [None, "supported", "unknown", 1, True])
def test_invalid_status(invalid: Any) -> None:
    with pytest.raises(ValueError):
        ResolvedParameter(definition(), invalid, "No evidence")


@pytest.mark.parametrize("invalid", [None, "", " \t\n", 1, True, []])
def test_invalid_reason(invalid: Any) -> None:
    with pytest.raises(ValueError):
        ResolvedParameter(definition(), CapabilityStatus.UNKNOWN, invalid)


def test_immutable() -> None:
    result = ResolvedParameter(definition(), CapabilityStatus.UNKNOWN, "No evidence")
    with pytest.raises(FrozenInstanceError):
        result.status = CapabilityStatus.SUPPORTED  # type: ignore[misc]


def test_value_semantics() -> None:
    first = ResolvedParameter(definition(), CapabilityStatus.UNKNOWN, "No evidence")
    second = ResolvedParameter(definition(), CapabilityStatus.UNKNOWN, "No evidence")
    assert first == second
    assert hash(first) == hash(second)
    assert replace(first, status=CapabilityStatus.SUPPORTED) != first


def test_reason_preserved() -> None:
    result = ResolvedParameter(
        definition(), CapabilityStatus.UNKNOWN, "  No evidence  "
    )
    assert result.reason == "  No evidence  "


def test_obd_definition() -> None:
    obd = ParameterDefinition(
        "rpm",
        "RPM",
        "",
        Protocol.OBD,
        0x0C,
        2,
        "rpm",
        "obd_pid",
        None,
        Priority.CRITICAL,
        10.0,
        "synthetic",
    )
    result = ResolvedParameter(obd, CapabilityStatus.UNKNOWN, "Bitmap unavailable")
    assert result.definition is obd
