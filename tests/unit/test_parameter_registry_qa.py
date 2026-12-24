from dataclasses import FrozenInstanceError, replace

import pytest

from subaru_mcp.obd.pids import PID_LENGTHS
from subaru_mcp.registry.model import (
    Capability,
    ParameterDefinition,
    ParameterRegistry,
    Priority,
    Protocol,
)


def definition() -> ParameterDefinition:
    return ParameterDefinition(
        id="qa_parameter",
        name="QA parameter",
        description="",
        protocol=Protocol.SSM,
        address=0,
        byte_length=1,
        unit="count",
        conversion="identity",
        capability=Capability(8, 0),
        priority=Priority.NORMAL,
        target_hz=1.0,
        source="synthetic-test",
    )


@pytest.mark.parametrize("address,length", [(0, 84), (0xFFFFFF, 1), (0xFFFFAC, 84)])
def test_ssm_address_boundaries(address, length):
    item = replace(definition(), address=address, byte_length=length)
    assert item.address + item.byte_length - 1 <= 0xFFFFFF


@pytest.mark.parametrize("index,bit", [(8, 7), (253, 0), (253, 7)])
def test_capability_boundaries(index, bit):
    capability = Capability(index, bit)
    assert replace(definition(), capability=capability).capability == capability


@pytest.mark.parametrize("pid", [pid for pid in PID_LENGTHS if pid != 0])
def test_scalar_pid_compatibility(pid):
    item = replace(
        definition(),
        protocol=Protocol.OBD,
        address=pid,
        byte_length=PID_LENGTHS[pid],
        conversion="obd_pid",
        capability=None,
    )
    assert item.byte_length == PID_LENGTHS[pid]


@pytest.mark.parametrize("frequency", [1, 0.001, 1e300])
def test_positive_frequency(frequency):
    assert replace(definition(), target_hz=frequency).target_hz == frequency


@pytest.mark.parametrize("frequency", ["1", None, 10**400, -float("inf")])
def test_invalid_frequency(frequency):
    with pytest.raises(ValueError):
        replace(definition(), target_hz=frequency)


@pytest.mark.parametrize(
    "changes",
    [
        {"capability": Capability(254, 0)},
        {"capability": Capability(True, 0)},
        {"capability": Capability(8, -1)},
        {"capability": Capability(8.0, 0)},
        {"address": 1.0},
        {"byte_length": 1.0},
        {"description": None},
        {"id": "Uppercase"},
        {"conversion": "obd_pid"},
        {"conversion": "__import__('os')"},
    ],
)
def test_invalid_definition_boundaries(changes):
    with pytest.raises(ValueError):
        replace(definition(), **changes)


def test_capability_is_frozen():
    capability = Capability(8, 0)
    with pytest.raises(FrozenInstanceError):
        capability.bit = 1


def test_registry_generator_snapshot_and_order():
    first = definition()
    second = replace(first, id="second")
    items = [second, first]
    registry = ParameterRegistry(iter(items))
    items.reverse()
    assert registry.definitions() == (second, first)
    assert registry.for_protocol(Protocol.SSM) == (second, first)
    assert registry.for_protocol(Protocol.OBD) == ()
    assert registry.get(first.id) is first


def test_duplicate_id_with_different_metadata():
    first = definition()
    with pytest.raises(ValueError):
        ParameterRegistry([first, replace(first, name="Different")])


@pytest.mark.parametrize("entry", [None, "parameter", 42])
def test_invalid_registry_entry(entry):
    with pytest.raises(ValueError):
        ParameterRegistry([definition(), entry])


def test_string_protocol_is_not_enum():
    with pytest.raises(ValueError):
        ParameterRegistry([definition()]).for_protocol("ssm")
