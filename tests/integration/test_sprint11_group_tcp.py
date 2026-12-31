"""Group read over the loopback simulator: the product path, end to end."""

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
from subaru_mcp.ssm.segmented import SegmentedStatus
from subaru_mcp.ssm.transport import SsmElmSession
from subaru_mcp.transport.tcp import TcpTransport

MEMORY = {0x000007: 0x00, 0x000008: 0x30, 0x000009: 0x80, 0x00000A: 0x7E}


ADDRESSES = (0xD9, 0xD8, 0x000007, 0x000008, 0x000009, 0x00000A)


def _read_policy():
    from subaru_mcp.ssm.policy import SsmReadPolicy

    registry = ParameterRegistry(
        ParameterDefinition(
            f"test_{address}",
            "Test",
            "",
            Protocol.SSM,
            address,
            1,
            "count",
            "identity",
            Capability(8, 0),
            Priority.NORMAL,
            1,
            "synthetic",
        )
        for address in ADDRESSES
    )
    return SsmReadPolicy(registry, b"123", b"ABCDE")


def _policy(*grants: tuple[int, ...]) -> SsmGroupReadPolicy:
    return SsmGroupReadPolicy(read_policy=_read_policy(), grants=frozenset(grants))


async def _read(
    addresses: list[int],
    *,
    groups: tuple[tuple[int, ...], ...],
    fault: str | None = None,
):
    ecu = VirtualEcu(
        ssm_id=b"123", rom_id=b"ABCDE", capabilities=b"\x01", memory=MEMORY
    )
    server = SimulatorServer(VirtualElm(ecu, group_fault=fault))
    await server.start()
    wire = TcpTransport("127.0.0.1", server.port)
    try:
        await wire.connect()
        driver = ElmDriver(wire, timeout=5.0)
        for command in ("ATE0", "ATL0", "ATS0"):
            await driver.command(command)
        session = SsmElmSession(driver, group_policy=_policy(*groups))
        transport = SsmCanTransport(session)
        await transport.initialize()
        try:
            return await transport.read_group(addresses), server.commands
        finally:
            await transport.close()
    finally:
        await server.close()


@pytest.mark.asyncio
async def test_two_addresses_over_the_wire() -> None:
    result, commands = await _read([0x000007, 0x000008], groups=((0x000007, 0x000008),))
    assert result.ok is True
    assert result.values == b"\x00\x30"
    assert "ATCAF0" in commands
    assert commands[-1] == "ATCAF1"
    assert "1008A80000000700" in commands


@pytest.mark.asyncio
async def test_four_addresses_over_the_wire() -> None:
    result, commands = await _read(
        [0x000007, 0x000008, 0x000009, 0x00000A],
        groups=((0x000007, 0x000008, 0x000009, 0x00000A),),
    )
    assert result.ok is True
    assert result.values == b"\x00\x30\x80\x7e"
    assert result.frames_sent == 3
    assert result.outcomes == ("flow_control", "silence", "answered")
    assert "ATST 0A" in commands and "ATST FF" in commands


@pytest.mark.asyncio
async def test_group_without_a_grant_never_reaches_the_wire() -> None:
    with pytest.raises(ElmCommandRejected):
        await _read([0x000007, 0x000008], groups=())


@pytest.mark.asyncio
async def test_flow_control_wait_stops_the_exchange() -> None:
    result, commands = await _read(
        [0x000007, 0x000008],
        groups=((0x000007, 0x000008),),
        fault="flow_wait",
    )
    assert result.status is SegmentedStatus.FLOW_CONTROL_WAIT
    assert result.values is None
    assert "2100080000000000" not in commands
