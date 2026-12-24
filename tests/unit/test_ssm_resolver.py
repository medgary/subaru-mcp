"""Acceptance tests for pure SSM capability resolution."""

from dataclasses import replace
from typing import Any

import pytest

from subaru_mcp.registry.capability import CapabilityStatus
from subaru_mcp.registry.model import (
    Capability,
    ParameterDefinition,
    Priority,
    Protocol,
)
from subaru_mcp.registry.ssm_resolver import resolve_ssm
from subaru_mcp.ssm.codec import EcuIdentity


def definition(index: int = 55, bit: int = 4) -> ParameterDefinition:
    return ParameterDefinition(
        "p70",
        "Roughness",
        "",
        Protocol.SSM,
        0xD9,
        1,
        "count",
        "identity",
        Capability(index, bit),
        Priority.CRITICAL,
        10.0,
        "synthetic",
    )


def identity(capabilities: bytes) -> EcuIdentity:
    return EcuIdentity(b"SIM", b"VIRT1", capabilities)


@pytest.mark.parametrize("bit", range(8))
@pytest.mark.parametrize("present", [True, False])
def test_each_bit(bit: int, present: bool) -> None:
    parameter = definition(bit=bit)
    value = (1 << bit) if present else (255 ^ (1 << bit))
    result = resolve_ssm(parameter, identity(bytes(47) + bytes([value])))
    expected = CapabilityStatus.SUPPORTED if present else CapabilityStatus.UNSUPPORTED
    assert result.status is expected
    assert result.definition is parameter
    assert result.reason.strip()


@pytest.mark.parametrize(
    ("address", "bit"), [(0xCE, 7), (0xCF, 6), (0xD8, 5), (0xD9, 4)]
)
def test_cylinder_mapping(address: int, bit: int) -> None:
    parameter = replace(definition(bit=bit), address=address)
    assert (
        resolve_ssm(parameter, identity(bytes(47) + bytes([1 << bit]))).status
        is CapabilityStatus.SUPPORTED
    )


@pytest.mark.parametrize("index", [8, 253])
def test_index_boundaries(index: int) -> None:
    data = bytes(index - 8) + b"\x10"
    assert (
        resolve_ssm(definition(index), identity(data)).status
        is CapabilityStatus.SUPPORTED
    )


@pytest.mark.parametrize("length", [0, 1, 46, 47])
def test_missing_byte(length: int) -> None:
    result = resolve_ssm(definition(), identity(bytes([255]) * length))
    assert result.status is CapabilityStatus.UNKNOWN
    assert result.reason.strip()


def test_missing_identity() -> None:
    assert resolve_ssm(definition(), None).status is CapabilityStatus.UNKNOWN


@pytest.mark.parametrize("invalid", [None, "p70", {}, True])
def test_invalid_definition(invalid: Any) -> None:
    with pytest.raises(ValueError):
        resolve_ssm(invalid, None)


def test_obd_rejected() -> None:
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
    with pytest.raises(ValueError):
        resolve_ssm(obd, None)


@pytest.mark.parametrize("invalid", [True, {}, b"", "ECU"])
def test_invalid_identity(invalid: Any) -> None:
    with pytest.raises(ValueError):
        resolve_ssm(definition(), invalid)


@pytest.mark.parametrize("invalid", [None, [], bytearray(48), "bits"])
def test_invalid_capabilities(invalid: Any) -> None:
    with pytest.raises(ValueError):
        resolve_ssm(definition(), identity(invalid))


def test_reasons_and_input_preservation() -> None:
    parameter = definition()
    ecu = identity(bytes(47) + b"\x10")
    results = (
        resolve_ssm(parameter, ecu),
        resolve_ssm(parameter, identity(bytes(48))),
        resolve_ssm(parameter, identity(bytes(47))),
        resolve_ssm(parameter, None),
    )
    assert len({result.reason for result in results}) == 4
    assert all(result.definition is parameter for result in results)
    assert ecu.capabilities == bytes(47) + b"\x10"
    assert parameter == definition()
