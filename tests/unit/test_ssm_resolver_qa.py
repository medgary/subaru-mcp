"""Final QA for SSM capability resolution."""

from dataclasses import replace

import pytest

from subaru_mcp.registry.capability import CapabilityStatus
from subaru_mcp.registry.model import (
    Capability,
    ParameterDefinition,
    ParameterRegistry,
    Priority,
    Protocol,
)
from subaru_mcp.registry.ssm_resolver import resolve_ssm
from subaru_mcp.simulator.diagnostic import DiagnosticScenario
from subaru_mcp.ssm.client import SsmClient, SsmClientError
from subaru_mcp.ssm.codec import EcuIdentity, decode_init


def parameter(index: int = 55, bit: int = 4) -> ParameterDefinition:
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


def identity(data: bytes) -> EcuIdentity:
    return EcuIdentity(b"SIM", b"VIRT1", data)


@pytest.mark.parametrize("bit", range(8))
def test_exhaustive_byte(bit: int) -> None:
    definition = parameter(bit=bit)
    for value in range(256):
        expected = (
            CapabilityStatus.SUPPORTED
            if (value // (2**bit)) % 2
            else CapabilityStatus.UNSUPPORTED
        )
        assert (
            resolve_ssm(definition, identity(bytes(47) + bytes([value]))).status
            is expected
        )


@pytest.mark.parametrize("index", [8, 55, 253])
def test_boundary_missing_then_present(index: int) -> None:
    definition = parameter(index)
    prefix = bytes([255]) * (index - 8)
    assert resolve_ssm(definition, identity(prefix)).status is CapabilityStatus.UNKNOWN
    assert (
        resolve_ssm(definition, identity(prefix + b"\x00")).status
        is CapabilityStatus.UNSUPPORTED
    )
    assert (
        resolve_ssm(definition, identity(prefix + b"\x10")).status
        is CapabilityStatus.SUPPORTED
    )


def test_registry_and_session_isolation() -> None:
    definition = parameter()
    registry = ParameterRegistry([definition])
    first = identity(bytes(47) + b"\x10")
    second = replace(first, rom_id=b"OTHER", capabilities=bytes(48))
    result = resolve_ssm(registry.get("p70"), first)
    assert result.definition is definition
    assert resolve_ssm(definition, second).status is CapabilityStatus.UNSUPPORTED
    assert resolve_ssm(definition, None).status is CapabilityStatus.UNKNOWN
    assert resolve_ssm(definition, first) == result
    assert first.capabilities == bytes(47) + b"\x10"


class IdentityTransport:
    def __init__(self, body: bytes) -> None:
        self.body = body
        self.requests = 0

    async def initialize(self) -> bytes:
        self.requests += 1
        return self.body

    async def read_address(self, address: int) -> bytes:
        raise AssertionError(f"Unexpected read: {address}")

    async def close(self) -> None:
        pass


@pytest.mark.asyncio
@pytest.mark.parametrize("opcode", [0xEA, 0xFF])
async def test_client_consistency(opcode: int) -> None:
    transport = IdentityTransport(bytes([opcode]) + b"SIMVIRT1" + bytes(47) + b"\xa5")
    client = SsmClient(transport)
    try:
        ecu = await client.initialize()
        for bit in range(8):
            result = resolve_ssm(parameter(bit=bit), ecu)
            assert (result.status is CapabilityStatus.SUPPORTED) is client.supports(
                55, bit
            )
        assert resolve_ssm(parameter(56), ecu).status is CapabilityStatus.UNKNOWN
        with pytest.raises(SsmClientError):
            client.supports(56, 4)
        assert transport.requests == 1
    finally:
        await client.close()


@pytest.mark.parametrize("is_can", [True, False])
@pytest.mark.parametrize("name", ["p0304_hot_load", "unsupported_parameter"])
def test_diagnostic_scenario(name: str, is_can: bool) -> None:
    scenario = DiagnosticScenario(name, protocol="6" if is_can else "3")
    request = b"\xaa" if is_can else b"\xbf"
    ecu = decode_init(
        scenario.ecu.handle_request(request, is_can=is_can), is_can=is_can
    )
    expected = (
        CapabilityStatus.UNSUPPORTED
        if name == "unsupported_parameter"
        else CapabilityStatus.SUPPORTED
    )
    assert resolve_ssm(parameter(), ecu).status is expected
    scenario.advance(60)
    later = decode_init(
        scenario.ecu.handle_request(request, is_can=is_can), is_can=is_can
    )
    assert resolve_ssm(parameter(), later).status is expected
    assert later == ecu
