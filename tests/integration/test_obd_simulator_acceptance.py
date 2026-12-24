"""End-to-end OBD capability acceptance over localhost TCP."""

import pytest

from subaru_mcp.elm.driver import ElmDriver
from subaru_mcp.obd.client import ObdClient
from subaru_mcp.obd.evidence import ObdCapabilityEvidence
from subaru_mcp.registry.capability import CapabilityStatus
from subaru_mcp.registry.model import ParameterDefinition, Priority, Protocol
from subaru_mcp.registry.obd_resolver import resolve_obd
from subaru_mcp.simulator.ecu import VirtualEcu
from subaru_mcp.simulator.elm import VirtualElm
from subaru_mcp.simulator.server import SimulatorServer
from subaru_mcp.transport.tcp import TcpTransport


def baro() -> ParameterDefinition:
    return ParameterDefinition(
        "baro",
        "Barometric pressure",
        "",
        Protocol.OBD,
        0x33,
        1,
        "kPa",
        "obd_pid",
        None,
        Priority.NORMAL,
        2.0,
        "synthetic",
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("code", ["3", "6"])
@pytest.mark.parametrize("extended", [False, True])
async def test_discovery_resolution(code: str, extended: bool) -> None:
    ecu = VirtualEcu(ssm_id=b"123", rom_id=b"ABCDE", capabilities=b"", memory={})
    payloads = {12: b"\x1f\x40"}
    if extended:
        payloads[51] = b"\x64"
    elm = VirtualElm(ecu, protocol=code, obd=payloads)
    server = SimulatorServer(elm)
    await server.start()
    wire = TcpTransport("127.0.0.1", server.port)
    try:
        await wire.connect()
        driver = ElmDriver(wire)
        for command in ("ATE0", "ATL0", "ATS0"):
            await driver.command(command)
        client = ObdClient(driver)
        evidence = await client.discover_evidence()
        first = bytes.fromhex("00100001" if extended else "00100000")
        second = bytes.fromhex("00002000") if extended else None
        assert evidence == ObdCapabilityEvidence(first, second)
        expected = (
            CapabilityStatus.SUPPORTED if extended else CapabilityStatus.UNSUPPORTED
        )
        assert resolve_obd(baro(), evidence).status is expected
        assert server.commands[3:] == (("0100", "0120") if extended else ("0100",))
        assert await client.discover() == (
            frozenset({12, 32}) if extended else frozenset({12})
        )
        if extended:
            assert (await client.read(0x33)).value == 100
        assert "0140" not in server.commands
    finally:
        await wire.close()
        await server.close()
