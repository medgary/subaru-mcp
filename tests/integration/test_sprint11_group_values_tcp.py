"""T-GR-06 and T-GR-07 on the product path: one exchange, assembled values."""

import pytest

from subaru_mcp.elm.driver import ElmCommandRejected, ElmDriver
from subaru_mcp.registry.model import (
    Capability,
    ParameterDefinition,
    ParameterRegistry,
    Priority,
    Protocol,
)
from subaru_mcp.simulator.ecu import VirtualEcu
from subaru_mcp.simulator.elm import VirtualElm
from subaru_mcp.simulator.server import SimulatorServer
from subaru_mcp.ssm.can import SsmCanTransport
from subaru_mcp.ssm.group import SsmGroupReadPolicy
from subaru_mcp.ssm.policy import SsmReadPolicy
from subaru_mcp.ssm.transport import SsmElmSession
from subaru_mcp.ssm.values import assemble, expand_addresses
from subaru_mcp.transport.tcp import TcpTransport

ONE_WIDE = ParameterDefinition(
    id="wide",
    name="Wide",
    description="two bytes at 0x000010",
    protocol=Protocol.SSM,
    address=0x000010,
    byte_length=2,
    unit="count",
    conversion="identity",
    capability=Capability(8, 7),
    priority=Priority.NORMAL,
    target_hz=1.0,
    source="synthetic",
)
TWO_WIDE = ParameterDefinition(
    id="other",
    name="Other",
    description="two bytes at 0x000020",
    protocol=Protocol.SSM,
    address=0x000020,
    byte_length=2,
    unit="count",
    conversion="identity",
    capability=Capability(8, 6),
    priority=Priority.NORMAL,
    target_hz=1.0,
    source="synthetic",
)

MEMORY = {0x000010: 0x12, 0x000011: 0x34, 0x000020: 0xAB, 0x000021: 0xCD}
CAPABILITIES = b"\xc0"


async def _read(definitions: tuple[ParameterDefinition, ...]):
    addresses = expand_addresses(definitions)
    registry = ParameterRegistry(definitions)
    ecu = VirtualEcu(
        ssm_id=b"123", rom_id=b"ABCDE", capabilities=CAPABILITIES, memory=MEMORY
    )
    server = SimulatorServer(VirtualElm(ecu))
    await server.start()
    wire = TcpTransport("127.0.0.1", server.port)
    try:
        await wire.connect()
        driver = ElmDriver(wire, timeout=5.0)
        for command in ("ATE0", "ATL0", "ATS0"):
            await driver.command(command)
        policy = SsmGroupReadPolicy(
            SsmReadPolicy(registry, b"123", b"ABCDE"), frozenset({addresses})
        )
        transport = SsmCanTransport(SsmElmSession(driver, group_policy=policy))
        await transport.initialize()
        try:
            result = await transport.read_group(addresses)
        finally:
            await transport.close()
        return addresses, result
    finally:
        await server.close()


@pytest.mark.asyncio
async def test_one_two_byte_value_in_one_exchange() -> None:
    """T-GR-06: a single wide parameter is one exchange and one value."""
    addresses, result = await _read((ONE_WIDE,))
    assert addresses == (0x10, 0x11)
    assert result.ok is True
    assert result.frames_sent == 2
    values = assemble((ONE_WIDE,), result.addresses, result.values or b"")
    assert len(values) == 1
    assert values[0].value == 0x1234


@pytest.mark.asyncio
async def test_two_two_byte_values_in_one_exchange() -> None:
    """T-GR-07: four addresses, two values, one packet, no split request."""
    addresses, result = await _read((ONE_WIDE, TWO_WIDE))
    assert addresses == (0x10, 0x11, 0x20, 0x21)
    assert result.ok is True
    assert result.frames_sent == 3
    values = assemble((ONE_WIDE, TWO_WIDE), result.addresses, result.values or b"")
    assert [item.value for item in values] == [0x1234, 0xABCD]
    assert [item.quality for item in values] == ["good", "good"]


@pytest.mark.asyncio
async def test_a_wide_value_needs_both_of_its_addresses_in_the_grant() -> None:
    """Half of a wide parameter is not a grant: the right is over the span."""
    ecu = VirtualEcu(
        ssm_id=b"123", rom_id=b"ABCDE", capabilities=CAPABILITIES, memory=MEMORY
    )
    server = SimulatorServer(VirtualElm(ecu))
    await server.start()
    wire = TcpTransport("127.0.0.1", server.port)
    try:
        await wire.connect()
        driver = ElmDriver(wire, timeout=5.0)
        for command in ("ATE0", "ATL0", "ATS0"):
            await driver.command(command)
        policy = SsmGroupReadPolicy(
            SsmReadPolicy(ParameterRegistry((ONE_WIDE,)), b"123", b"ABCDE"),
            frozenset({(0x10, 0x11)}),
        )
        transport = SsmCanTransport(SsmElmSession(driver, group_policy=policy))
        await transport.initialize()
        try:
            # The span is granted and permitted; a set that is neither is not.
            with pytest.raises(ElmCommandRejected):
                await transport.read_group((0x10, 0x20))
        finally:
            await transport.close()
    finally:
        await server.close()
