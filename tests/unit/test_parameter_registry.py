from dataclasses import FrozenInstanceError, replace

import pytest

from subaru_mcp.registry.model import (
    Capability,
    ParameterDefinition,
    ParameterRegistry,
    Priority,
    Protocol,
)


def roughness() -> ParameterDefinition:
    return ParameterDefinition(
        id="roughness_4",
        name="Cylinder Roughness 4",
        description="Candidate misfire counter",
        protocol=Protocol.SSM,
        address=0xD9,
        byte_length=1,
        unit="count",
        conversion="identity",
        capability=Capability(55, 4),
        priority=Priority.CRITICAL,
        target_hz=10.0,
        source="reference-analysis:P70",
    )


def rpm() -> ParameterDefinition:
    return replace(
        roughness(),
        id="rpm",
        name="Engine RPM",
        protocol=Protocol.OBD,
        address=0x0C,
        byte_length=2,
        unit="rpm",
        conversion="obd_pid",
        capability=None,
    )


def test_metadata():
    item = roughness()
    assert item.address == 0xD9
    assert item.capability == Capability(55, 4)
    assert item.target_hz == 10.0


def test_immutable():
    with pytest.raises(FrozenInstanceError):
        roughness().target_hz = 2.0


@pytest.mark.parametrize(
    "changes",
    [
        {"id": ""},
        {"id": "bad id"},
        {"name": " "},
        {"unit": ""},
        {"source": ""},
        {"protocol": "ssm"},
        {"address": -1},
        {"address": 0x1000000},
        {"address": True},
        {"byte_length": 0},
        {"byte_length": True},
        {"byte_length": 85},
        {"address": 0xFFFFFF, "byte_length": 2},
        {"conversion": "eval(x)"},
        {"capability": Capability(7, 4)},
        {"capability": Capability(55, 8)},
        {"capability": Capability(55, True)},
        {"capability": None},
        {"priority": "critical"},
        {"target_hz": 0},
        {"target_hz": -1},
        {"target_hz": float("nan")},
        {"target_hz": float("inf")},
        {"target_hz": True},
    ],
)
def test_invalid_metadata(changes):
    with pytest.raises(ValueError):
        replace(roughness(), **changes)


@pytest.mark.parametrize(
    "changes",
    [
        {"address": 0},
        {"address": 0x100},
        {"address": 0x99},
        {"byte_length": 1},
        {"capability": Capability(55, 4)},
        {"conversion": "identity"},
    ],
)
def test_invalid_obd(changes):
    with pytest.raises(ValueError):
        replace(rpm(), **changes)


def test_registry_order_and_lookup():
    first, second = roughness(), rpm()
    registry = ParameterRegistry([first, second])
    assert registry.definitions() == (first, second)
    assert registry.get("rpm") is second
    assert registry.for_protocol(Protocol.SSM) == (first,)
    assert registry.for_protocol(Protocol.OBD) == (second,)


def test_empty_registry():
    registry = ParameterRegistry()
    assert registry.definitions() == ()
    with pytest.raises(KeyError):
        registry.get("missing")


def test_duplicate_id():
    item = roughness()
    with pytest.raises(ValueError):
        ParameterRegistry([item, item])


def test_registry_snapshot():
    items = [roughness()]
    registry = ParameterRegistry(items)
    items.clear()
    assert len(registry.definitions()) == 1


def test_aliases_allowed():
    item = roughness()
    alias = replace(item, id="roughness_alias")
    assert ParameterRegistry([item, alias]).definitions() == (item, alias)


def test_unknown_protocol_filter():
    with pytest.raises(ValueError):
        ParameterRegistry().for_protocol("unknown")
