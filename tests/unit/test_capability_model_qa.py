"""Additional capability model acceptance tests."""

import json
from dataclasses import FrozenInstanceError, asdict, replace

import pytest

from subaru_mcp.registry.capability import CapabilityStatus, ResolvedParameter
from subaru_mcp.registry.model import (
    Capability,
    ParameterDefinition,
    ParameterRegistry,
    Priority,
    Protocol,
)


def _definition() -> ParameterDefinition:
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


def test_nested_definition_frozen() -> None:
    result = ResolvedParameter(
        _definition(), CapabilityStatus.UNKNOWN, "Missing evidence"
    )
    with pytest.raises(FrozenInstanceError):
        result.definition.address = 0  # type: ignore[misc]
    capability = result.definition.capability
    assert capability is not None
    with pytest.raises(FrozenInstanceError):
        capability.bit = 0  # type: ignore[misc]


def test_status_isolation() -> None:
    definition = _definition()
    results = tuple(
        ResolvedParameter(definition, status, "Evidence") for status in CapabilityStatus
    )
    assert len(set(results)) == 3
    assert all(result.definition is definition for result in results)


def test_reason_participates_in_equality() -> None:
    first = ResolvedParameter(
        _definition(), CapabilityStatus.UNKNOWN, "Missing evidence"
    )
    assert replace(first, reason="Other evidence") != first
    assert len({first, replace(first, reason="Other evidence")}) == 2


@pytest.mark.parametrize("reason", ["\u00a0", "\u2003", "\u3000\t"])
def test_unicode_blank_reason(reason: str) -> None:
    with pytest.raises(ValueError):
        ResolvedParameter(_definition(), CapabilityStatus.UNKNOWN, reason)


def test_registry_identity_preserved() -> None:
    definition = _definition()
    registry = ParameterRegistry([definition])
    result = ResolvedParameter(
        registry.get("p70"), CapabilityStatus.SUPPORTED, "Bit set"
    )
    assert result.definition is registry.get("p70") is definition
    assert registry.definitions() == (definition,)


@pytest.mark.parametrize("status", list(CapabilityStatus))
def test_json_snapshot(status: CapabilityStatus) -> None:
    result = ResolvedParameter(_definition(), status, "Evidence")
    payload = json.loads(json.dumps(asdict(result)))
    assert payload["status"] == status.value
    assert payload["reason"] == "Evidence"
    assert payload["definition"]["protocol"] == "ssm"
    assert payload["definition"]["capability"] == {"byte_index": 55, "bit": 4}
    payload["definition"]["capability"]["bit"] = 0
    assert result.definition.capability == Capability(55, 4)


def test_obd_json_snapshot() -> None:
    definition = ParameterDefinition(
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
    result = ResolvedParameter(
        definition, CapabilityStatus.UNKNOWN, "Bitmap unavailable"
    )
    payload = json.loads(json.dumps(asdict(result)))
    assert payload["definition"]["protocol"] == "obd"
    assert payload["definition"]["capability"] is None
    assert payload["status"] == "unknown"
